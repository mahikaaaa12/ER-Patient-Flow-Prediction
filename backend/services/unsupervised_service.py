import logging
import threading
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd

from .artifact_loader import artifact_loader
from .monitoring_service import monitoring_service
from .supervised_service import supervised_service
from ..utils.feature_engineering import engineer_unsupervised_features
from ..schemas.data_quality import DataQualityReport
from ..schemas.hospital_state import HospitalState
from ..schemas.unsupervised import (
    FlowPatternResponse,
    SurgeDetectionResponse,
    UnsupervisedPredictionResponse,
)

logger = logging.getLogger("erflow.unsupervised_service")


SURGE_DETECTOR_NAME = "Hybrid K-Means and Statistical Surge Detector"
SURGE_ZSCORE_THRESHOLD = 2.5
SURGE_ZSCORE_ELEVATED = 2.0
SURGE_ZSCORE_RECOVERY = 1.5
SURGE_CLUSTER_DIST_THRESHOLD = 3.67
SURGE_CLUSTER_ELEVATED_THRESHOLD = 2.15
SURGE_CLUSTER_RECOVERY_THRESHOLD = 2.0
SURGE_OCCUPANCY_THRESHOLD = 88.0
SURGE_OCCUPANCY_RECOVERY = 82.0
SURGE_HYSTERESIS_STEPS = 2

# Empirically fitted (hour_of_day, is_weekend) normal arrival baselines (mean, std)
# computed exclusively on chronological Train split (rows 0..5255, ER_dataset.csv).
SURGE_DIURNAL_BASELINES: Dict[Tuple[int, int], Tuple[float, float]] = {
    (0, 0): (9.3248, 3.9875), (0, 1): (12.5323, 3.5929),
    (1, 0): (9.0955, 3.6634), (1, 1): (12.4032, 3.3557),
    (2, 0): (8.7006, 3.1347), (2, 1): (12.5161, 3.7185),
    (3, 0): (9.2611, 3.2407), (3, 1): (12.6452, 3.3540),
    (4, 0): (8.7771, 3.4429), (4, 1): (12.2581, 3.8022),
    (5, 0): (9.1529, 3.3034), (5, 1): (12.4516, 3.1761),
    (6, 0): (8.9745, 3.5173), (6, 1): (12.4839, 3.5609),
    (7, 0): (9.2739, 3.4074), (7, 1): (12.7903, 3.5164),
    (8, 0): (18.7580, 4.1191), (8, 1): (21.8548, 4.0926),
    (9, 0): (18.8981, 4.0179), (9, 1): (22.0323, 2.6977),
    (10, 0): (18.6879, 4.6477), (10, 1): (21.7903, 4.1217),
    (11, 0): (18.7070, 3.9195), (11, 1): (22.4839, 3.5005),
    (12, 0): (18.5669, 4.6413), (12, 1): (20.8065, 3.6612),
    (13, 0): (18.6688, 3.3881), (13, 1): (21.2581, 3.3969),
    (14, 0): (18.1338, 3.3743), (14, 1): (22.1452, 3.6388),
    (15, 0): (18.4076, 3.4733), (15, 1): (22.6129, 3.5221),
    (16, 0): (18.7070, 3.6502), (16, 1): (22.4516, 3.8695),
    (17, 0): (18.7070, 3.5051), (17, 1): (21.2742, 3.7773),
    (18, 0): (28.8981, 4.9071), (18, 1): (32.3387, 5.0113),
    (19, 0): (29.2930, 4.8242), (19, 1): (32.6613, 5.0145),
    (20, 0): (28.9554, 4.7909), (20, 1): (31.1613, 4.8458),
    (21, 0): (28.7643, 4.5856), (21, 1): (33.1613, 4.6841),
    (22, 0): (29.1656, 4.9197), (22, 1): (31.8548, 4.6689),
    (23, 0): (9.0637, 3.0206), (23, 1): (12.5645, 3.7224),
}


def get_surge_policy_config() -> Dict[str, float]:
    """Return the canonical surge detection thresholds active across ERFlow."""
    return {
        "z_surge": SURGE_ZSCORE_THRESHOLD,
        "z_elevated": SURGE_ZSCORE_ELEVATED,
        "z_recovery": SURGE_ZSCORE_RECOVERY,
        "cluster_dist_surge": SURGE_CLUSTER_DIST_THRESHOLD,
        "cluster_dist_elevated": SURGE_CLUSTER_ELEVATED_THRESHOLD,
        "cluster_dist_recovery": SURGE_CLUSTER_RECOVERY_THRESHOLD,
        "occupancy_elevated": SURGE_OCCUPANCY_THRESHOLD,
        "occupancy_recovery": SURGE_OCCUPANCY_RECOVERY,
        "hysteresis_steps": float(SURGE_HYSTERESIS_STEPS),
    }


class UnsupervisedService:
    """Handles inference for K-Means Demand Pattern Discovery and 4-State Hybrid Surge Detection."""

    def __init__(self) -> None:
        self._state_lock = threading.Lock()
        self._facility_alert_states: Dict[str, Dict[str, Any]] = {}

    def reset_surge_state(self, facility_id: Optional[str] = None) -> None:
        """Reset stateful hysteresis tracking for a facility (or all facilities)."""
        with self._state_lock:
            if facility_id is None:
                self._facility_alert_states.clear()
            else:
                self._facility_alert_states.pop(facility_id, None)

    def _transition_alert_state(
        self,
        facility_id: str,
        raw_surge: bool,
        elevated: bool,
        is_calm_recovery: bool,
    ) -> str:
        """Apply 4-state hysteresis transition (NORMAL <-> ELEVATED_RISK <-> SURGE_DETECTED <-> RECOVERY)."""
        with self._state_lock:
            entry = self._facility_alert_states.setdefault(
                facility_id,
                {"state": "NORMAL", "recovery_streak": 0, "elevated_streak": 0},
            )
            cur = entry["state"]
            if raw_surge:
                nxt = "SURGE_DETECTED"
                entry["recovery_streak"] = 0
                entry["elevated_streak"] = 0
            elif cur in ("SURGE_DETECTED", "RECOVERY"):
                entry["recovery_streak"] = (entry["recovery_streak"] + 1) if is_calm_recovery else 0
                if entry["recovery_streak"] >= SURGE_HYSTERESIS_STEPS:
                    nxt = "ELEVATED_RISK" if elevated else "NORMAL"
                    entry["recovery_streak"] = 0
                else:
                    nxt = "RECOVERY"
            elif elevated:
                nxt = "ELEVATED_RISK"
                entry["elevated_streak"] = 0
            elif cur == "ELEVATED_RISK":
                entry["elevated_streak"] = (entry["elevated_streak"] + 1) if is_calm_recovery else 0
                nxt = "NORMAL" if entry["elevated_streak"] >= SURGE_HYSTERESIS_STEPS else "ELEVATED_RISK"
            else:
                nxt = "NORMAL"
            entry["state"] = nxt
            return nxt

    def _prepare_features(self, state: HospitalState) -> pd.DataFrame:
        state_dict = state.model_dump()
        # If waiting time is not provided, estimate using supervised regressor
        if state.waiting_time_minutes is None:
            wt_res = supervised_service.predict_waiting_time(state)
            state_dict["waiting_time_minutes"] = wt_res.waiting_time_minutes

        return engineer_unsupervised_features(state_dict)

    def predict_flow_pattern(self, state: HospitalState) -> FlowPatternResponse:
        """Assign current ER state to K-Means cluster and compute standardized geometric distance metrics."""
        t0 = monitoring_service.record_inference_start("flow_pattern_model")
        try:
            scaler = artifact_loader.unsupervised_scaler
            kmeans = artifact_loader.kmeans_model
            pca = artifact_loader.pca_model
            if scaler is None or kmeans is None or pca is None:
                raise RuntimeError("Required K-Means clustering artifacts (scaler, kmeans_model, pca_model) are not loaded.")

            df_feat = self._prepare_features(state)
            feat_arr = df_feat.to_numpy(dtype=np.float64)
            if not np.all(np.isfinite(feat_arr)):
                raise ValueError("Non-finite input feature values encountered during flow pattern clustering.")

            X_scaled = scaler.transform(df_feat)
            if not np.all(np.isfinite(X_scaled)):
                raise ValueError("Non-finite values produced after StandardScaler transformation.")

            centers = np.asarray(kmeans.cluster_centers_, dtype=np.float64)
            if centers.ndim != 2 or centers.shape[0] == 0 or not np.all(np.isfinite(centers)):
                raise RuntimeError("Invalid or non-finite K-Means cluster centroids.")

            # Exact Euclidean distances in standardized 6-feature space
            distances = np.linalg.norm(centers - X_scaled, axis=1)
            if not np.all(np.isfinite(distances)):
                raise ValueError("Non-finite centroid distances computed during K-Means assignment.")

            cluster_id = int(np.argmin(distances))
            min_dist = max(0.0, float(distances[cluster_id]))
            sorted_dists = np.sort(distances)
            distance_margin = max(0.0, float(sorted_dists[1] - sorted_dists[0])) if len(sorted_dists) >= 2 else 0.0

            # Bounded inverse-distance similarity index in (0, 1] without arbitrary floors or ceilings
            similarity_score = float(1.0 / (1.0 + min_dist))
            distance_map = {str(idx): round(max(0.0, float(d)), 4) for idx, d in enumerate(distances)}

            # Cluster label lookup
            cluster_labels = {
                0: "High Demand",
                1: "Medium Demand",
                2: "Low Demand"
            }
            pattern_name = cluster_labels.get(cluster_id, "Standard Demand")

            descriptions = {
                "High Demand": "Severe patient influx and elevated waiting times. High strain on staff and beds.",
                "Medium Demand": "Moderate arrival volume with steady patient throughput and controlled queue levels.",
                "Low Demand": "Normal operational baseline with minimal waiting times and ample bed capacity."
            }

            # 2D PCA Coordinates projected into 0-100 display range
            pca_coords = pca.transform(X_scaled)[0]
            if not np.all(np.isfinite(pca_coords)):
                raise ValueError("Non-finite PCA coordinates computed during flow pattern projection.")
            x_norm = float(np.clip(round((pca_coords[0] + 3.5) / 7.0 * 100, 1), 2.0, 98.0))
            y_norm = float(np.clip(round((pca_coords[1] + 3.0) / 6.0 * 100, 1), 2.0, 98.0))

            m_name, m_ver, val_status = artifact_loader.get_runtime_model_info("flow_pattern_model")
            mode_str = "DEMO" if str(state.forecast_mode or "").strip().lower() == "demo" else "REAL"
            est_fields = ["waiting_time_minutes"] if state.waiting_time_minutes is None else []
            resp = FlowPatternResponse(
                pattern_name=pattern_name,
                cluster_id=cluster_id,
                description=descriptions.get(pattern_name, "Operational state consistent with baseline patterns."),
                current_point={"x": x_norm, "y": y_norm},
                model_name=m_name,
                model_version=m_ver,
                mode=mode_str,
                generated_at=datetime.now(timezone.utc).isoformat(),
                observation_timestamp=state.observation_timestamp,
                validation_status=val_status,
                centroid_distance=round(min_dist, 4),
                similarity_score=round(similarity_score, 4),
                distance_margin=round(distance_margin, 4),
                nearest_centroid_distances=distance_map,
                is_calibrated_probability=False,
                confidence=None,
                data_quality=DataQualityReport(
                    status="complete",
                    estimated_fields=est_fields,
                ),
            )
            monitoring_service.record_inference_success(
                "flow_pattern_model",
                t0,
                {
                    "pattern_name": pattern_name,
                    "cluster_id": cluster_id,
                    "centroid_distance": resp.centroid_distance,
                    "similarity_score": resp.similarity_score,
                    "distance_margin": resp.distance_margin,
                    "is_calibrated_probability": False,
                },
                state.model_dump(),
            )
            return resp
        except Exception as e:
            monitoring_service.record_inference_error("flow_pattern_model", str(e))
            raise

    def detect_surge(self, state: HospitalState, *, stateful: bool = False) -> SurgeDetectionResponse:
        """Detect arrival surges and capacity risk using calibrated diurnal Z-score, K-Means tail distance, and 4-state lifecycle."""
        t0 = monitoring_service.record_inference_start("high_demand_model")
        try:
            scaler = artifact_loader.unsupervised_scaler
            kmeans = artifact_loader.kmeans_model
            if scaler is None or kmeans is None:
                raise RuntimeError("Required surge detector artifacts (scaler, kmeans_model) are not loaded.")

            df_feat = self._prepare_features(state)
            if not np.all(np.isfinite(df_feat.to_numpy(dtype=np.float64))):
                raise ValueError("Non-finite input feature values encountered during surge detection.")

            X_scaled = scaler.transform(df_feat)
            if not np.all(np.isfinite(X_scaled)):
                raise ValueError("Non-finite scaled features encountered during surge detection.")

            # 1. Cluster-based tail anomaly signal (Euclidean distance in standardized 6D K-Means space)
            min_dist = float(np.min(np.linalg.norm(kmeans.cluster_centers_ - X_scaled, axis=1)))
            if not np.all(np.isfinite(min_dist)):
                raise ValueError("Non-finite K-Means centroid distance encountered during surge detection.")
            cluster_anomaly = bool(min_dist >= SURGE_CLUSTER_DIST_THRESHOLD)
            cluster_elevated = bool(min_dist >= SURGE_CLUSTER_ELEVATED_THRESHOLD)

            # 2. Diurnal statistical arrival Z-score signal (calibrated strictly on Train 0..5255)
            hour = int(state.hour_of_day)
            wknd = int(state.is_weekend) if state.is_weekend is not None else (1 if int(state.day_of_week) >= 5 else 0)
            baseline_mean, baseline_std = SURGE_DIURNAL_BASELINES.get((hour, wknd), (18.5, 4.0))
            baseline_std = max(1.5, float(baseline_std))

            norm_lo = max(1, int(round(baseline_mean - baseline_std)))
            norm_hi = int(round(baseline_mean + baseline_std))
            normal_baseline_str = f"{norm_lo}–{norm_hi}"

            current_rate = float(state.arrival_rate)
            arrival_z = (current_rate - baseline_mean) / baseline_std
            stat_threshold = round(baseline_mean + SURGE_ZSCORE_THRESHOLD * baseline_std, 1)
            deviation = ((current_rate - baseline_mean) / max(1.0, baseline_mean)) * 100.0
            dev_str = f"{'+' if deviation >= 0 else ''}{round(deviation)}%"
            statistical_anomaly = bool(arrival_z >= SURGE_ZSCORE_THRESHOLD)
            statistical_elevated = bool(arrival_z >= SURGE_ZSCORE_ELEVATED)

            # 3. Operational capacity threshold signal (triggers ELEVATED_RISK; corroborated capacity pressure)
            occ_val = float(state.occupancy_percent)
            operational_threshold = bool(occ_val > SURGE_OCCUPANCY_THRESHOLD)

            triggered_signals = []
            if cluster_anomaly:
                triggered_signals.append("cluster_anomaly")
            if statistical_anomaly:
                triggered_signals.append("statistical_anomaly")
            if operational_threshold:
                triggered_signals.append("operational_threshold")

            signals_breakdown = {
                "cluster_anomaly": {
                    "triggered": cluster_anomaly,
                    "elevated": cluster_elevated,
                    "label": "Cluster-Based Tail Anomaly (K-Means P99.5)",
                    "metric": "nearest_centroid_distance",
                    "value": round(min_dist, 3),
                    "threshold": SURGE_CLUSTER_DIST_THRESHOLD,
                    "elevated_threshold": SURGE_CLUSTER_ELEVATED_THRESHOLD,
                },
                "statistical_anomaly": {
                    "triggered": statistical_anomaly,
                    "elevated": statistical_elevated,
                    "label": "Diurnal Statistical Arrival Z-Score",
                    "metric": "arrival_rate_diurnal_z",
                    "value": round(current_rate, 1),
                    "z_score": round(arrival_z, 3),
                    "z_threshold": SURGE_ZSCORE_THRESHOLD,
                    "z_elevated_threshold": SURGE_ZSCORE_ELEVATED,
                    "threshold": stat_threshold,
                    "baseline_range": normal_baseline_str,
                    "deviation_percent": dev_str,
                },
                "operational_threshold": {
                    "triggered": operational_threshold,
                    "label": "Operational Occupancy Capacity Threshold",
                    "metric": "occupancy_percent",
                    "value": round(occ_val, 1),
                    "threshold": SURGE_OCCUPANCY_THRESHOLD,
                    "recovery_threshold": SURGE_OCCUPANCY_RECOVERY,
                },
            }

            # 4. 4-State Lifecycle Decision (NORMAL / ELEVATED_RISK / SURGE_DETECTED / RECOVERY)
            raw_surge = bool(statistical_anomaly or cluster_anomaly)
            elevated_cond = bool(operational_threshold or statistical_elevated or cluster_elevated)
            is_calm_recovery = bool(
                arrival_z < SURGE_ZSCORE_RECOVERY
                and occ_val <= SURGE_OCCUPANCY_RECOVERY
                and min_dist < SURGE_CLUSTER_RECOVERY_THRESHOLD
            )

            fac_key = state.facility_id or "FAC-DEFAULT"
            if stateful:
                alert_state = self._transition_alert_state(fac_key, raw_surge, elevated_cond, is_calm_recovery)
            else:
                if raw_surge:
                    alert_state = "SURGE_DETECTED"
                elif elevated_cond:
                    alert_state = "ELEVATED_RISK"
                else:
                    alert_state = "NORMAL"

            is_surge = bool(alert_state == "SURGE_DETECTED")
            if alert_state == "SURGE_DETECTED":
                status = "ANOMALOUS SURGE DETECTED"
                severity = (
                    "High"
                    if (arrival_z >= 3.5 or min_dist >= 5.0 or (statistical_anomaly and operational_threshold))
                    else "Moderate"
                )
                description = (
                    f"Arrival velocity ({current_rate:.0f} pts/hr, Z={arrival_z:+.2f}) or multivariate demand strain "
                    f"(K-Means dist={min_dist:.2f}) significantly exceeds normal diurnal expectations ({normal_baseline_str} pts/hr)."
                )
            elif alert_state == "RECOVERY":
                status = "SURGE RECOVERY MONITORING"
                severity = "Moderate"
                description = (
                    f"Acute surge thresholds have cleared ({current_rate:.0f} pts/hr, Z={arrival_z:+.2f}); "
                    f"maintaining recovery hysteresis watch until strain remains below {SURGE_OCCUPANCY_RECOVERY:.0f}% occupancy."
                )
            elif alert_state == "ELEVATED_RISK":
                status = "ELEVATED OPERATIONAL RISK"
                severity = "Moderate"
                description = (
                    f"Elevated capacity or arrival pressure ({occ_val:.0f}% occupancy, {current_rate:.0f} pts/hr, "
                    f"Z={arrival_z:+.2f}) detected without an acute anomalous arrival shock."
                )
            else:
                status = "NORMAL OPERATIONAL LOAD"
                severity = "Low"
                description = (
                    f"Current arrival volume ({current_rate:.0f} pts/hr, Z={arrival_z:+.2f}) and bed utilization "
                    f"are within expected operating limits for hour {hour}:00."
                )

            detected_at = f"{((hour - 1) % 12) + 1}:30 {'PM' if hour >= 12 else 'AM'}"

            sg_name, sg_ver, sg_val_status = artifact_loader.get_runtime_model_info("high_demand_model")
            mode_str = "DEMO" if str(state.forecast_mode or "").strip().lower() == "demo" else "REAL"
            est_fields = ["waiting_time_minutes"] if state.waiting_time_minutes is None else []
            resp = SurgeDetectionResponse(
                is_surge=is_surge,
                alert_state=alert_state,
                status=status,
                severity=severity,
                current_arrival_rate=float(round(current_rate, 1)),
                normal_arrival_rate=normal_baseline_str,
                deviation_percent=dev_str,
                arrival_z_score=round(arrival_z, 3),
                detected_at=detected_at,
                description=description,
                model_name=sg_name or SURGE_DETECTOR_NAME,
                model_version=sg_ver,
                mode=mode_str,
                generated_at=datetime.now(timezone.utc).isoformat(),
                observation_timestamp=state.observation_timestamp,
                validation_status=sg_val_status,
                triggered_signals=triggered_signals,
                signals=signals_breakdown,
                policy_thresholds=get_surge_policy_config(),
                data_quality=DataQualityReport(
                    status="complete",
                    estimated_fields=est_fields,
                ),
            )
            monitoring_service.record_inference_success(
                "high_demand_model",
                t0,
                {
                    "status": status,
                    "alert_state": alert_state,
                    "is_surge": is_surge,
                    "arrival_z_score": resp.arrival_z_score,
                    "triggered_signals": triggered_signals,
                },
                state.model_dump(),
            )
            monitoring_service.record_surge_evaluation(
                alert_state=alert_state,
                is_surge=is_surge,
                triggered_signals=triggered_signals,
                facility_id=fac_key,
            )
            return resp
        except Exception as e:
            monitoring_service.record_inference_error("high_demand_model", str(e))
            raise

    def detect_surge_sequence(
        self,
        states: Sequence[HospitalState],
        *,
        facility_id: Optional[str] = None,
        reset: bool = True,
    ) -> List[SurgeDetectionResponse]:
        """Evaluate an ordered sequence of hourly telemetry states using persistent 4-state hysteresis."""
        if reset:
            self.reset_surge_state(facility_id)
        results: List[SurgeDetectionResponse] = []
        for st in states:
            target_st = st.model_copy(update={"facility_id": facility_id}) if facility_id else st
            results.append(self.detect_surge(target_st, stateful=True))
        return results

    def predict_all(self, state: HospitalState) -> UnsupervisedPredictionResponse:
        """Run both pattern clustering and surge detection with cooperative cancellation."""
        from .inference_executor import InferenceCancelledError, is_current_inference_cancelled

        flow = self.predict_flow_pattern(state)
        if is_current_inference_cancelled():
            raise InferenceCancelledError("Unsupervised prediction cancelled before surge detection.")
        surge = self.detect_surge(state)
        return UnsupervisedPredictionResponse(
            flow_pattern=flow,
            surge_detection=surge
        )


unsupervised_service = UnsupervisedService()
