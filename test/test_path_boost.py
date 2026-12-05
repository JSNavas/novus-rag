"""Small identifier boost on top of RRF (not a full reranker)."""
from novus_cli import _identifier_tokens, _path_bonus


def test_identifier_tokens_split_camel_and_plural():
    tokens = _identifier_tokens("GetAllHealthInsurancesController")
    assert "health" in tokens
    assert "insurances" in tokens
    assert "insurance" in tokens
    assert "controller" not in tokens


def test_path_bonus_prefers_store_comment():
    rows = {
        "store": {"path": "app/Http/Controllers/Api/Comments/StoreCommentController.php"},
        "vue": {"path": "resources/js/Components/Comments/CreateComment.vue"},
    }
    scores = {key: 0.0 for key in rows}
    _path_bonus("Where is a comment stored?", rows, scores, 0.03)
    assert scores["store"] > scores["vue"]


def test_path_bonus_prefers_command_handler_over_event():
    rows = {
        "command": {"path": "src/CoreContext/Surgery/Application/"
                            "UpdateSurgeryBillingStatus/"
                            "UpdateSurgeryBillingStatusCommandHandler.php"},
        "event": {"path": "src/CoreContext/Surgery/Domain/Event/"
                          "SurgeryBillingStatusUpdatedEvent.php"},
    }
    scores = {key: 0.0 for key in rows}
    _path_bonus("Where is the billing data of a surgery updated?", rows, scores, 0.03)
    assert scores["command"] > scores["event"]


def test_path_bonus_prefers_get_all_when_listing():
    rows = {
        "getall": {"path": "app/Http/Controllers/Api/HealthInsurances/"
                           "GetAllHealthInsurancesController.php"},
        "trait": {"path": "app/Traits/BelongsToHealthInsurance.php"},
    }
    scores = {key: 0.0 for key in rows}
    _path_bonus("Where are health insurances listed?", rows, scores, 0.03)
    assert scores["getall"] > scores["trait"]
