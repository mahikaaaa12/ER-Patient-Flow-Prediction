import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import numpy as np

logger = logging.getLogger(__name__)

MODEL_HEALTH_AVAILABLE = "AVAILABLE"
MODEL_HEALTH_DEGRADED = "DEGRADED"
MODEL_HEALTH_UNAVAILABLE = "UNAVAILABLE"
MODEL_HEALTH_VALIDATION_FAILED = "VALIDATION_FAILED"
MODEL_HEALTH_UNKNOWN = "UNKNOWN"

REFERENCE_DISTRIBUTIONS = {
    "arrival_rate": {"mean": 25.0, "std": 10.0},
    "occupancy_percent": {"mean": 70.0, "std": 15.0},
    "patients_waiting": {"mean": 20.0, "std": 12.0},
}

EXPECTED_MODELS = [
    "waiting_time_model",
    "crowding_model",
    "high_demand_model",
    "flow_pattern_model",
    "patient_volume_model",
]


class MLMonitoringService:
    """
    Lightweight telemetry & operational health monitoring service for backend ML models.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._metrics: Dict[str, Dict[str, Any]] = {}
        self._recent_inputs: Dict[str, List[Dict[str, float]]] = {}
        self._reset_all()

    def _reset_all(self) -> None:
        with self._lock:
            for model_key in EXPECTED_MODELS:
                self._metrics[model_key] = self._init_model_metric(model_key)
                self._recent_inputs[model_key] = []
            self._surge_stats: Dict[str, Any] = {
                "total_evaluations": 0,
                "surge_alerts_generated": 0,
                "elevated_risk_events": 0,
                "recovery_events": 0,
                "normal_events": 0,
                "confirmed_surge_events": 0,
                "false_positives": 0,
                "false_negatives": 0,
                "true_negatives": 0,
                "detection_delay_hours_total": 0.0,
                "detection_delay_samples": 0,
                "mean_detection_delay_hours": None,
                "precision": None,
                "recall": None,
                "f1": None,
                "outcome_history": [],
            }

    def _get_default_model_name(self, model_key: str) -> str:
        names = {
            "waiting_time_model": "Supervised XGBoost Regressor",
            "crowding_model": "Supervised XGBoost Classifier",
            "high_demand_model": "Hybrid K-Means and Statistical Surge Detector",
            "flow_pattern_model": "Unsupervised K-Means + PCA (Geometric Distance)",
            "patient_volume_model": "Statistical Direct Ridge Forecaster",
        }
        return names.get(model_key, model_key)

    def record_inference_start(self, model_key: str) -> float:
        return time.perf_counter()

    def record_inference_success(
        self,
        model_key: str,
        start_time: float,
        prediction: Any = None,
        input_features: Optional[Dict[str, Any]] = None,
    ) -> float:
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        with self._lock:
            m = self._metrics.setdefault(model_key, self._init_model_metric(model_key))

            m["inference_count"] += 1
            m["last_latency_ms"] = round(latency_ms, 2)
            m["total_latency_ms"] += latency_ms
            m["avg_latency_ms"] = round(m["total_latency_ms"] / m["inference_count"], 2)
            m["last_inference_timestamp"] = datetime.now(timezone.utc).isoformat()
            m["status"] = "online"

            if m["min_latency_ms"] is None or latency_ms < m["min_latency_ms"]:
                m["min_latency_ms"] = round(latency_ms, 2)
            if m["max_latency_ms"] is None or latency_ms > m["max_latency_ms"]:
                m["max_latency_ms"] = round(latency_ms, 2)

            if prediction is not None:
                m["latest_prediction"] = prediction

            if input_features and isinstance(input_features, dict):
                buf = self._recent_inputs.setdefault(model_key, [])
                buf.append({k: float(v) for k, v in input_features.items() if isinstance(v, (int, float, np.number))})
                if len(buf) > 50:
                    buf.pop(0)

        return latency_ms

    def record_inference_error(self, model_key: str, error_msg: str) -> None:
        with self._lock:
            m = self._metrics.setdefault(model_key, self._init_model_metric(model_key))
            m["error_count"] += 1
            m["status"] = "degraded" if m["inference_count"] > 0 else "offline"
            m["last_error"] = error_msg
        logger.error(f"Inference error recorded for '{model_key}': {error_msg}")

    def record_inference_timeout(
        self,
        model_key: str,
        duration_ms: Optional[float] = None,
        reason: str = "Inference execution deadline exceeded",
    ) -> None:
        with self._lock:
            m = self._metrics.setdefault(model_key, self._init_model_metric(model_key))
            m["timeout_count"] = m.get("timeout_count", 0) + 1
            m["error_count"] += 1
            m["status"] = "degraded"
            if duration_ms is not None:
                m["last_latency_ms"] = round(float(duration_ms), 2)
            m["last_error"] = reason
        logger.warning(f"Inference timeout recorded for '{model_key}': {reason}")

    def record_validation_failure(self, model_key: str) -> None:
        with self._lock:
            m = self._metrics.setdefault(model_key, self._init_model_metric(model_key))
            m["validation_failures"] += 1

    def set_model_offline(self, model_key: str, reason: str = "Artifact missing") -> None:
        with self._lock:
            m = self._metrics.setdefault(model_key, self._init_model_metric(model_key))
            m["status"] = "offline"
            m["last_error"] = reason

    def check_input_drift(self, model_key: str) -> Dict[str, Any]:
        with self._lock:
            buf = list(self._recent_inputs.get(model_key, []))
        if len(buf) < 5:
            return {
                "drift_status": "Monitoring baseline unavailable",
                "message": "Insufficient inference history (<5 samples) to establish baseline comparison.",
                "has_drift": False,
            }

        z_scores = []
        for feat, ref in REFERENCE_DISTRIBUTIONS.items():
            vals = [sample[feat] for sample in buf if feat in sample]
            if vals:
                sample_mean = np.mean(vals)
                z = abs(sample_mean - ref["mean"]) / ref["std"]
                z_scores.append(z)

        if not z_scores:
            return {
                "drift_status": "Monitoring baseline unavailable",
                "message": "Required reference features absent from input payload.",
                "has_drift": False,
            }

        max_z = float(np.max(z_scores))
        if max_z > 3.0:
            return {
                "drift_status": "Drift Detected",
                "message": f"Input feature distribution shifted by {max_z:.2f} SDs from training baseline.",
                "has_drift": True,
                "max_z_score": round(max_z, 2),
            }
        return {
            "drift_status": "Normal",
            "message": f"Input feature values within baseline bounds (max Z-score: {max_z:.2f}).",
            "has_drift": False,
            "max_z_score": round(max_z, 2),
        }

    def record_surge_evaluation(
        self,
        alert_state: str,
        is_surge: bool,
        triggered_signals: Optional[List[str]] = None,
        facility_id: Optional[str] = None,
    ) -> None:
        """Track surge alert counts and 4-state transitions for operational monitoring."""
        with self._lock:
            s = self._surge_stats
            s["total_evaluations"] += 1
            st = (alert_state or "NORMAL").upper()
            if st == "SURGE_DETECTED" or is_surge:
                s["surge_alerts_generated"] += 1
            elif st == "ELEVATED_RISK":
                s["elevated_risk_events"] += 1
            elif st == "RECOVERY":
                s["recovery_events"] += 1
            else:
                s["normal_events"] += 1

    def record_surge_outcome(
        self,
        actual_is_surge: bool,
        predicted_is_surge: bool,
        detection_delay_hours: Optional[float] = None,
        facility_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record ground-truth / operator-verified surge outcome to compute running precision, recall, and delay."""
        with self._lock:
            s = self._surge_stats
            if actual_is_surge and predicted_is_surge:
                s["confirmed_surge_events"] += 1
            elif (not actual_is_surge) and predicted_is_surge:
                s["false_positives"] += 1
            elif actual_is_surge and (not predicted_is_surge):
                s["false_negatives"] += 1
            else:
                s["true_negatives"] += 1

            if detection_delay_hours is not None and actual_is_surge and predicted_is_surge:
                s["detection_delay_hours_total"] += float(detection_delay_hours)
                s["detection_delay_samples"] += 1
                s["mean_detection_delay_hours"] = round(
                    s["detection_delay_hours_total"] / s["detection_delay_samples"], 3
                )

            tp = s["confirmed_surge_events"]
            fp = s["false_positives"]
            fn = s["false_negatives"]
            prec = (tp / (tp + fp)) if (tp + fp) > 0 else None
            rec = (tp / (tp + fn)) if (tp + fn) > 0 else None
            f1 = (2 * prec * rec / (prec + rec)) if (prec is not None and rec is not None and (prec + rec) > 0) else None
            s["precision"] = round(prec, 4) if prec is not None else None
            s["recall"] = round(rec, 4) if rec is not None else None
            s["f1"] = round(f1, 4) if f1 is not None else None

            hist = s["outcome_history"]
            hist.append({
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "facility_id": facility_id or "FAC-DEFAULT",
                "actual_is_surge": bool(actual_is_surge),
                "predicted_is_surge": bool(predicted_is_surge),
                "cumulative_precision": s["precision"],
                "cumulative_recall": s["recall"],
                "mean_detection_delay_hours": s["mean_detection_delay_hours"],
            })
            if len(hist) > 100:
                hist.pop(0)
            return self.get_surge_operational_metrics()

    def get_surge_operational_metrics(self) -> Dict[str, Any]:
        """Return thread-safe snapshot of surge alert, precision/recall over time, and detection delay metrics."""
        with self._lock:
            snap = dict(self._surge_stats)
            snap["outcome_history"] = list(self._surge_stats["outcome_history"])
            return snap

    def compute_model_health_status(
        self,
        model_key: str,
        metric: Dict[str, Any],
        artifact_loader: Any = None,
    ) -> str:
        """
        Authoritative server-side determination of model operational health:
        AVAILABLE | DEGRADED | UNAVAILABLE | VALIDATION_FAILED | UNKNOWN
        """
        if artifact_loader is None:
            return MODEL_HEALTH_UNKNOWN

        load_err = getattr(artifact_loader, "last_load_error", None)
        if not artifact_loader.is_loaded:
            if load_err and any(
                tok in str(load_err).lower()
                for tok in ("manifest", "checksum", "integrity", "compatibility", "validation")
            ):
                return MODEL_HEALTH_VALIDATION_FAILED
            return MODEL_HEALTH_UNAVAILABLE

        if not getattr(artifact_loader, "manifest_verified", False):
            return MODEL_HEALTH_VALIDATION_FAILED

        val_status = str(metric.get("validation_status") or "").strip().upper()
        if val_status.startswith("FAIL") or "VALIDATION_FAILED" in val_status:
            return MODEL_HEALTH_VALIDATION_FAILED

        artifact_checker = getattr(artifact_loader, "is_model_artifact_loaded", None)
        if callable(artifact_checker) and not artifact_checker(model_key):
            return MODEL_HEALTH_UNAVAILABLE

        if metric.get("status") == "offline":
            return MODEL_HEALTH_UNAVAILABLE

        drift = metric.get("drift_info") or {}
        if (
            metric.get("status") == "degraded"
            or (metric.get("error_count") or 0) > 0
            or (metric.get("timeout_count") or 0) > 0
            or ((metric.get("last_latency_ms") or 0) > 500)
            or bool(drift.get("has_drift"))
        ):
            return MODEL_HEALTH_DEGRADED

        return MODEL_HEALTH_AVAILABLE

    def get_monitoring_report(self) -> Dict[str, Any]:
        try:
            import pathlib
            from .artifact_loader import artifact_loader
            from .model_manifest import MONITORING_KEY_TO_MODEL_ID, _lookup_latest_experiment_metadata
        except Exception:
            artifact_loader = None
            MONITORING_KEY_TO_MODEL_ID = {}
            _lookup_latest_experiment_metadata = None

        with self._lock:
            report = {}
            for model_key in EXPECTED_MODELS:
                m = dict(self._metrics.get(model_key, self._init_model_metric(model_key)))
                m["drift_info"] = self.check_input_drift(model_key)
                m["last_loaded_at"] = (
                    getattr(artifact_loader, "last_loaded_at", None)
                    if artifact_loader is not None
                    else None
                )
                m["manifest_verified"] = (
                    bool(artifact_loader.manifest_verified)
                    if artifact_loader is not None
                    else False
                )
                m["sha256_verified"] = m["manifest_verified"]
                if artifact_loader is not None and artifact_loader.is_loaded:
                    m_name, m_ver, val_status = artifact_loader.get_runtime_model_info(model_key)
                    m["version"] = m_ver
                    m["model_version"] = m_ver
                    m["validation_status"] = val_status
                    m["manifest_model_name"] = m_name
                    manifest = getattr(artifact_loader, "manifest", None)
                    if manifest is not None:
                        resolved_id = MONITORING_KEY_TO_MODEL_ID.get(model_key, model_key)
                        entry = manifest.models.get(resolved_id)
                        if entry is not None:
                            m["model_id"] = entry.model_id
                            m["model_algorithm"] = entry.model_type
                            m["lifecycle_stage"] = entry.lifecycle_stage
                            m["evaluation_report"] = entry.evaluation_report
                            m["latest_experiment_id"] = entry.latest_experiment_id
                            if _lookup_latest_experiment_metadata is not None:
                                exp_meta = _lookup_latest_experiment_metadata(
                                    entry,
                                    artifact_root=pathlib.Path(artifact_loader.artifacts_dir),
                                )
                                m["last_evaluation_timestamp"] = exp_meta.get("last_evaluation_timestamp")
                                m["evaluation_decision"] = exp_meta.get("evaluation_decision")
                m["health_status"] = self.compute_model_health_status(model_key, m, artifact_loader)
                if model_key == "high_demand_model":
                    m["surge_operational_metrics"] = self.get_surge_operational_metrics()
                report[model_key] = m
            return report

    def get_system_alerts(self) -> List[Dict[str, Any]]:
        alerts = []
        with self._lock:
            snapshot = {k: dict(v) for k, v in self._metrics.items()}
        for model_key, m in snapshot.items():
            name = m["model_name"]
            if m["status"] == "offline":
                alerts.append({
                    "severity": "critical",
                    "model": name,
                    "type": "model_unavailable",
                    "message": f"{name} is currently OFFLINE or un-registered.",
                })
            if m.get("timeout_count", 0) >= 2:
                alerts.append({
                    "severity": "warning",
                    "model": name,
                    "type": "inference_timeouts",
                    "message": f"{name} timed out {m['timeout_count']} time(s).",
                })
            if m["error_count"] >= 3:
                alerts.append({
                    "severity": "warning",
                    "model": name,
                    "type": "repeated_failures",
                    "message": f"{name} has logged {m['error_count']} inference failures.",
                })
            if m["last_latency_ms"] and m["last_latency_ms"] > 500:
                alerts.append({
                    "severity": "warning",
                    "model": name,
                    "type": "high_latency",
                    "message": f"{name} experienced elevated inference latency ({m['last_latency_ms']} ms).",
                })
            if m["validation_failures"] >= 5:
                alerts.append({
                    "severity": "info",
                    "model": name,
                    "type": "invalid_input_rate",
                    "message": f"{name} has intercepted {m['validation_failures']} invalid input payloads.",
                })

            drift = self.check_input_drift(model_key)
            if drift.get("has_drift"):
                alerts.append({
                    "severity": "warning",
                    "model": name,
                    "type": "input_drift",
                    "message": f"{name}: {drift['message']}",
                })

        try:
            from .inference_executor import inference_executor

            conc = inference_executor.get_concurrency_metrics()
            if conc.get("rejected_requests", 0) > 0:
                alerts.append({
                    "severity": "warning",
                    "model": "Inference Executor",
                    "type": "concurrency_overload",
                    "message": f"Inference queue/capacity rejected {conc['rejected_requests']} request(s).",
                })
            if conc.get("timeout_count", 0) > 0 or conc.get("engine_timeout_count", 0) > 0:
                total_to = conc.get("timeout_count", 0) + conc.get("engine_timeout_count", 0)
                alerts.append({
                    "severity": "warning",
                    "model": "Inference Executor",
                    "type": "execution_timeouts",
                    "message": f"Inference executor recorded {total_to} execution/engine timeout(s).",
                })
        except Exception:
            pass
        return alerts

    def _init_model_metric(self, model_key: str) -> Dict[str, Any]:
        return {
            "model_key": model_key,
            "model_name": self._get_default_model_name(model_key),
            "version": "1.0.0",
            "status": "online",
            "inference_count": 0,
            "error_count": 0,
            "timeout_count": 0,
            "validation_failures": 0,
            "last_inference_timestamp": None,
            "last_latency_ms": None,
            "avg_latency_ms": 0.0,
            "min_latency_ms": None,
            "max_latency_ms": None,
            "latest_prediction": None,
            "total_latency_ms": 0.0,
        }


monitoring_service = MLMonitoringService()
