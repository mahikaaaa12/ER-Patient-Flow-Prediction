import pytest
from app.chatbot.chatbot_service import chatbot_service
from app.chatbot.intent_detector import intent_detector
from app.schemas.chat_schema import ChatRequest
from app.schemas.prediction_schema import Intent
from app.ml_service.backend_client import backend_client
from app.ml_service.model_adapters import load_real_models


@pytest.fixture(autouse=True)
def setup_models():
    load_real_models(backend_client)


@pytest.fixture
def chat_service():
    return chatbot_service


def test_supported_intents_and_paraphrases(chat_service):
    history_168 = [24.0 + (i % 8) for i in range(168)]
    default_ctx = {
        "features": {
            "arrival_rate": 28.0,
            "patients_waiting": 25,
            "occupancy_percent": 78.0,
            "available_beds": 8,
            "available_doctors": 5,
            "available_nurses": 9,
            "severity_level": 3.0,
            "hour_of_day": 18,
            "recent_arrival_history": history_168,
        }
    }

    queries_and_intents = [
        ("What is the current waiting time?", Intent.WAITING_TIME.value),
        ("Why is the wait so high?", Intent.WAITING_TIME.value),
        ("how long are patients waiting", Intent.WAITING_TIME.value),
        ("waiting-time risk", Intent.WAITING_TIME.value),
        ("queue getting longer", Intent.WAITING_TIME.value),
        ("Will the ER be crowded?", Intent.CROWDING.value),
        ("Why is crowding high?", Intent.CROWDING.value),
        ("how busy is the emergency room", Intent.CROWDING.value),
        ("How many patients are expected?", Intent.PATIENT_VOLUME.value),
        ("Is demand increasing?", Intent.PATIENT_VOLUME.value),
        ("What flow pattern are we seeing?", Intent.FLOW_PATTERN.value),
        ("What operational cluster are we in?", Intent.FLOW_PATTERN.value),
        ("Is there a surge right now?", Intent.HIGH_DEMAND_PERIOD.value),
        ("Are we experiencing a high demand spike?", Intent.HIGH_DEMAND_PERIOD.value),
        ("What is the overall ER status?", Intent.GENERAL_STATUS.value),
        ("What is causing the current pressure?", Intent.GENERAL_STATUS.value),
        ("What are the ESI level 1 triage guidelines?", Intent.KNOWLEDGE_QUERY.value),
    ]

    for query, expected_intent in queries_and_intents:
        req = ChatRequest(message=query, context=default_ctx)
        resp = chat_service.process_message(req)
        assert resp.intent == expected_intent, f"Failed intent for '{query}': got {resp.intent}, expected {expected_intent}"
        assert resp.response and len(resp.response) > 20
        if expected_intent not in (Intent.KNOWLEDGE_QUERY.value,):
            assert resp.data is not None
            assert resp.data.get("source_type") == "backend_prediction"


def test_conversational_followup_memory(chat_service):
    default_ctx = {
        "features": {
            "arrival_rate": 36.0,
            "patients_waiting": 32,
            "occupancy_percent": 85.0,
            "available_beds": 4,
            "available_doctors": 4,
            "available_nurses": 7,
            "severity_level": 3.5,
            "hour_of_day": 19,
        }
    }

    req1 = ChatRequest(message="What is the waiting time right now?", context=default_ctx)
    resp1 = chat_service.process_message(req1)
    assert resp1.intent == Intent.WAITING_TIME.value
    sid = resp1.session_id

    req2 = ChatRequest(message="Why is it high?", session_id=sid, context=default_ctx)
    resp2 = chat_service.process_message(req2)
    assert resp2.intent == Intent.WAITING_TIME.value
    assert "contributing factors" in resp2.response.lower() or "strongest factors" in resp2.response.lower()

    req3 = ChatRequest(message="What about later tonight?", session_id=sid, context=default_ctx)
    resp3 = chat_service.process_message(req3)
    assert resp3.intent == Intent.WAITING_TIME.value
    assert "peak" in resp3.response.lower() or "forecasted" in resp3.response.lower()


def test_unknown_queries(chat_service):
    resp1 = chat_service.process_message(ChatRequest(message="Tell me a joke about bananas"))
    assert resp1.intent == Intent.UNKNOWN.value
    assert "understand" in resp1.response.lower() or "help" in resp1.response.lower()

    resp2 = chat_service.process_message(ChatRequest(message="wait"))
    assert resp2.intent in (Intent.UNKNOWN.value, Intent.WAITING_TIME.value)


def test_intent_matrix_output(chat_service):
    test_phrases = [
        "What is the current waiting time?",
        "Why is crowding risk critical?",
        "How many arrivals expected in the next 6 hours?",
        "Is there a surge period right now?",
        "What operational cluster flow are we in?",
        "What is the overall ER status?",
        "Is there a surge?",
    ]
    for phrase in test_phrases:
        res = intent_detector.detect_intent(phrase)
        assert res["intent"] != Intent.UNKNOWN.value
        assert res["confidence"] > 0.5
