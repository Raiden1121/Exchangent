from exangent.domain.exploration_ranking import ExplorationPreference
from exangent.domain.preference_estimate import EstimateEvidence, SchoolEstimateInput
from exangent.services.preference_estimate import PreferenceEstimateService


class Adapter:
    def __init__(self, output):
        self.output = output
        self.calls = []

    def estimate(self, payload):
        self.calls.append(payload)
        return self.output


def _inputs():
    preferences = [ExplorationPreference(id="p1", key="other", value="想要安靜的校園")]
    schools = [SchoolEstimateInput(
        school_id="s1", school_name="Example", country="Czech", city="Prague",
        evidence=[{"source_id": "src-1", "excerpt": "The campus has quiet study rooms.",
                   "title": "Campus life", "url": "https://example.edu/life"}],
    )]
    return preferences, schools


def test_general_knowledge_estimate_can_score_a_free_text_preference():
    preferences, schools = _inputs()
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.7,
        "value": "可能有安靜的自習空間", "reason": "根據一般大學校園情況估計。",
        "basis": "general_knowledge", "uncertainty": "未核對校內空間",
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)
    assert result[0].score == 0.7
    assert result[0].basis == "general_knowledge"
    assert result[0].source_quotes == []
    assert adapter.calls[0]["preferences"][0]["text"] == "想要安靜的校園"


def test_general_knowledge_score_without_uncertainty_gets_subjective_label():
    preferences, schools = _inputs()
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.6,
        "value": "可能符合", "reason": "依一般情況粗估", "basis": "general_knowledge",
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]
    assert result.score == 0.6
    assert result.basis == "general_knowledge"
    assert "AI" in result.uncertainty
    assert "主觀" in result.uncertainty


def test_relevant_researched_source_must_be_used_before_accepting_ai_only_score():
    preferences = [ExplorationPreference(id="p1", key="climate", value="全年約20-30度")]
    schools = [SchoolEstimateInput(
        school_id="s1", school_name="Example", country="France", city="Lyon",
        evidence=[{"source_id": "climate-1", "preference_id": "p1", "status": "usable",
                   "excerpt": "July mean daily maximum temperature is 26 C.",
                   "title": "Lyon climate normals", "url": "https://weather.example.org/lyon"}],
    )]
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.8,
        "value": "氣候適合", "basis": "general_knowledge", "uncertainty": "粗估",
    }]})

    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]

    assert result.basis == "unknown"
    assert result.score is None
    assert len(adapter.calls) == 2
    assert adapter.calls[1]["focus_pairs"] == [{"school_id": "s1", "preference_id": "p1"}]


def test_unrelated_quote_cannot_stand_in_for_found_preference_evidence():
    preferences = [ExplorationPreference(id="p1", key="climate", value="不要長年下雨")]
    schools = [SchoolEstimateInput(
        school_id="s1", school_name="Example", country="France", city="Lyon",
        evidence=[
            {"source_id": "climate-1", "preference_id": "p1", "status": "usable",
             "excerpt": "Annual precipitation is 800 mm.", "title": "Climate normals"},
            {"source_id": "campus-1", "status": "usable",
             "excerpt": "The university has a library.", "title": "Campus overview"},
        ],
    )]
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.7,
        "value": "氣候可能適合", "basis": "mixed", "uncertainty": "資料不完整",
        "source_quotes": [{"source_id": "campus-1", "excerpt": "The university has a library."}],
    }]})

    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]

    assert result.basis == "unknown"
    assert result.score is None


def test_search_unavailable_does_not_count_as_no_sources_found():
    preferences = [ExplorationPreference(id="p1", key="climate", value="不要長年下雨")]
    schools = [SchoolEstimateInput(
        school_id="s1", school_name="Example", country="France", city="Lyon",
        research_unavailable_preference_ids=["p1"],
    )]
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.7,
        "value": "可能適合", "basis": "general_knowledge", "uncertainty": "未查到來源",
    }]})

    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]

    assert result.basis == "unknown"
    assert result.score is None
    assert "搜尋" in result.reason
    assert adapter.calls == []


def test_unavailable_research_blocks_only_its_own_preference():
    preferences = [
        ExplorationPreference(id="climate", key="climate", value="不要長年下雨"),
        ExplorationPreference(id="campus", key="other", value="安靜的校園"),
    ]
    schools = [SchoolEstimateInput(
        school_id="s1", school_name="Example", country="France", city="Lyon",
        research_unavailable_preference_ids=["climate"],
    )]
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": item.id, "score": 0.6,
        "value": "可能符合", "basis": "general_knowledge", "uncertainty": "無來源",
    } for item in preferences]})

    results = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)

    assert [item.basis for item in results] == ["unknown", "general_knowledge"]
    assert len(adapter.calls) == 1


def test_climate_match_from_one_month_is_labelled_as_inference():
    preferences = [ExplorationPreference(id="p1", key="climate", value="全年約20-30度且不要長年下雨")]
    schools = [SchoolEstimateInput(
        school_id="s1", school_name="Example", country="France", city="Lyon",
        evidence=[{"source_id": "climate-1", "preference_id": "p1",
                   "excerpt": "July mean daily maximum temperature is 26 C.",
                   "title": "Lyon climate normals", "url": "https://weather.example.org/lyon"}],
    )]
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.8,
        "value": "July mean daily maximum temperature is 26 C.",
        "reason": "The cited month suggests a warm summer.",
        "basis": "source_grounded", "uncertainty": "",
        "source_quotes": [{"source_id": "climate-1",
                           "excerpt": "July mean daily maximum temperature is 26 C."}],
    }]})

    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]

    assert result.basis == "mixed"
    assert result.uncertainty


def test_estimator_batches_thirteen_preferences_for_same_school_cohort():
    preferences = [ExplorationPreference(id=f"p{i}", key="other", value=f"偏好 {i}")
                   for i in range(13)]
    schools = [SchoolEstimateInput(school_id=f"s{i}", school_name=f"School {i}",
                                   country="France") for i in range(2)]

    class BatchAdapter:
        def __init__(self):
            self.calls = []

        def estimate(self, payload):
            self.calls.append(payload)
            return {"estimates": [{
                "school_id": school["school_id"], "preference_id": pref["id"],
                "score": 0.5, "value": "粗估", "basis": "general_knowledge",
            } for pref in payload["preferences"] for school in payload["schools"]]}

    adapter = BatchAdapter()
    results = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)
    assert len(results) == 26
    assert [len(call["preferences"]) for call in adapter.calls] == [12, 1]
    assert all([school["school_id"] for school in call["schools"]] == ["s0", "s1"]
               for call in adapter.calls)


def test_unverified_source_quote_is_rejected_per_item():
    preferences, schools = _inputs()
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.9,
        "value": "安靜", "reason": "有安靜教室", "basis": "source_grounded",
        "uncertainty": "", "source_quotes": [{"source_id": "src-1", "excerpt": "Guaranteed silence"}],
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)
    assert result[0].score is None
    assert result[0].basis == "unknown"


def test_duplicate_pair_and_extra_school_cannot_replace_valid_result():
    preferences, schools = _inputs()
    valid = {"school_id": "s1", "preference_id": "p1", "score": 0.6,
             "value": "普通", "reason": "一般知識", "basis": "general_knowledge", "uncertainty": "待查"}
    adapter = Adapter({"estimates": [valid, {**valid, "score": 1.0}, {**valid, "school_id": "other"}]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)
    assert len(result) == 1
    assert result[0].score == 0.6


def test_cost_estimate_accepts_housing_range_and_estimated_conversion():
    preferences, schools = _inputs()
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.65,
        "value": "學生每月費用約 EUR 500–750", "reason": "住宿與日常開支合計推估",
        "basis": "mixed", "uncertainty": "未取得完整學生預算",
        "source_quotes": [{"source_id": "src-1", "excerpt": "quiet study rooms"}],
        "estimate_range": {"lower": 500, "upper": 750, "unit": "EUR", "period": "month",
                           "includes_housing": True, "approx_twd_lower": 17000,
                           "approx_twd_upper": 25500, "conversion_note": "匯率亦為推估"},
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)
    assert result[0].estimate_range.includes_housing is True
    assert result[0].estimate_range.approx_twd_upper == 25500


def test_same_source_with_multiple_excerpts_can_cite_either_excerpt():
    preferences, schools = _inputs()
    schools[0].evidence.append(EstimateEvidence(source_id="src-1", excerpt="The library opens late.",
                                                title="Campus life"))
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.7,
        "value": "quiet study rooms", "reason": "有安靜的自習空間", "basis": "source_grounded",
        "source_quotes": [{"source_id": "src-1", "excerpt": "quiet study rooms"}],
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]
    assert result.score == 0.7
    assert result.basis == "source_grounded"


def test_unrelated_sourced_claim_is_downgraded_to_mixed():
    preferences, schools = _inputs()
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.7,
        "value": "校園距機場只要 10 分鐘", "reason": "依據來源推測", "basis": "source_grounded",
        "source_quotes": [{"source_id": "src-1", "excerpt": "quiet study rooms"}],
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]
    assert result.basis == "mixed"
    assert "推論" in result.uncertainty


def test_cost_estimate_requires_month_and_housing():
    preferences, schools = _inputs()
    preferences[0] = ExplorationPreference(id="p1", key="other", value="生活費低一點")
    base = {"school_id": "s1", "preference_id": "p1", "score": 0.7,
            "value": "EUR 500", "basis": "general_knowledge"}
    intervals = [None,
                 {"lower": 500, "upper": 700, "unit": "EUR", "period": "week", "includes_housing": True},
                 {"lower": 500, "upper": 700, "unit": "EUR", "period": "month", "includes_housing": False}]
    for interval in intervals:
        adapter = Adapter({"estimates": [{**base, "estimate_range": interval}]})
        result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]
        assert result.basis == "unknown"


def test_cost_preference_accepts_labelled_qualitative_estimate_without_a_monthly_number():
    preferences, schools = _inputs()
    preferences[0] = ExplorationPreference(id="p1", key="lifestyle", value="生活費不要太高")
    schools[0].evidence = []
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.65,
        "value": "生活成本可能相對較低", "reason": "依學校所在國家的整體生活成本概況推估。",
        "basis": "general_knowledge", "uncertainty": "沒有核對校區城市與住宿價格",
    }]})

    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]

    assert result.score == 0.65
    assert result.basis == "general_knowledge"
    assert result.estimate_range is None


def test_partial_price_cannot_be_claimed_as_sourced_monthly_budget():
    preferences, schools = _inputs()
    preferences[0] = ExplorationPreference(id="p1", key="other", value="生活費低一點")
    schools[0].evidence = [EstimateEvidence(
        source_id="price", excerpt="An unspecified fee is CZK 800.", title="Costs",
        preference_id="p1", status="partial", scope="city",
    )]
    adapter = Adapter({"estimates": [{
        "school_id": "s1", "preference_id": "p1", "score": 0.7,
        "value": "學生每月 CZK 800", "basis": "source_grounded",
        "source_quotes": [{"source_id": "price", "excerpt": "CZK 800"}],
        "estimate_range": {"lower": 800, "upper": 800, "unit": "CZK", "period": "month",
                           "includes_housing": True},
    }]})
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]
    assert result.basis == "mixed"


def test_invalid_score_and_empty_model_batch_leave_preference_unknown():
    preferences, schools = _inputs()
    invalid = Adapter({"estimates": [{"school_id": "s1", "preference_id": "p1",
                                      "score": 1.4, "basis": "general_knowledge"}]})
    empty = Adapter({"estimates": []})
    for adapter in (invalid, empty):
        result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]
        assert result.basis == "unknown"
        assert result.score is None


def test_missing_and_rejected_estimates_retry_with_the_same_school_cohort():
    preferences = [ExplorationPreference(id="p1", key="lifestyle", value="生活費低一點")]
    schools = [SchoolEstimateInput(school_id=f"s{i}", school_name=f"School {i}",
                                   country="Canada") for i in range(3)]

    class SequencedAdapter:
        def __init__(self):
            self.calls = []

        def estimate(self, payload):
            self.calls.append(payload)
            if len(self.calls) == 1:
                return {"estimates": [
                    {"school_id": "s0", "preference_id": "p1", "score": 0.8,
                     "value": "每月 CAD 1400–1800", "basis": "general_knowledge",
                     "estimate_range": {"lower": 1400, "upper": 1800, "unit": "CAD",
                                        "period": "month", "includes_housing": True}},
                    {"school_id": "s1", "preference_id": "p1", "score": 0.6,
                     "value": "每月 CAD 2000", "basis": "general_knowledge"},
                ]}
            return {"estimates": [
                {"school_id": "s1", "preference_id": "p1", "score": 0.6,
                 "value": "每月 CAD 1800–2200", "basis": "general_knowledge",
                 "estimate_range": {"lower": 1800, "upper": 2200, "unit": "CAD",
                                    "period": "month", "includes_housing": True}},
                {"school_id": "s2", "preference_id": "p1", "score": 0.4,
                 "value": "每月 CAD 2200–2600", "basis": "general_knowledge",
                 "estimate_range": {"lower": 2200, "upper": 2600, "unit": "CAD",
                                    "period": "month", "includes_housing": True}},
            ]}

    adapter = SequencedAdapter()
    estimates = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)

    assert [item.score for item in estimates] == [0.8, 0.6, 0.4]
    assert len(adapter.calls) == 2
    assert [item["school_id"] for item in adapter.calls[1]["schools"]] == ["s0", "s1", "s2"]
    assert {(item["school_id"], item["preference_id"]) for item in adapter.calls[1]["focus_pairs"]} == {
        ("s1", "p1"), ("s2", "p1"),
    }
    assert adapter.calls[1]["reference_estimates"][0]["school_id"] == "s0"


def test_failed_large_estimate_batch_retries_all_six_schools_with_less_evidence():
    preferences = [ExplorationPreference(id="p1", key="transport", value="離機場近一點")]
    schools = [SchoolEstimateInput(
        school_id=f"s{i}", school_name=f"School {i}", country="France",
        evidence=[] if i == 5 else [EstimateEvidence(
            source_id=f"source-{i}-{j}", excerpt=f"Fact {j} for School {i}.", title="School page",
        ) for j in range(8)],
    ) for i in range(6)]

    class LimitedAdapter:
        def __init__(self):
            self.calls = []

        def estimate(self, payload):
            self.calls.append(payload)
            if any(len(school["evidence"]) > 3 for school in payload["schools"]):
                raise RuntimeError("request too large")
            return {"estimates": [{
                "school_id": school["school_id"], "preference_id": "p1",
                "score": 0.8 - index * 0.1, "value": "依區域交通概況推估",
                "reason": "一般知識估計", "basis": "general_knowledge",
                "uncertainty": "未核對實際校區路線",
            } for index, school in enumerate(payload["schools"])]}

    adapter = LimitedAdapter()
    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)

    assert len(adapter.calls) == 2
    assert [school["school_id"] for school in adapter.calls[1]["schools"]] == [f"s{i}" for i in range(6)]
    assert max(len(school["evidence"]) for school in adapter.calls[1]["schools"]) == 3
    assert [round(item.score, 1) for item in result] == [0.8, 0.7, 0.6, 0.5, 0.4, 0.3]
    assert result[-1].basis == "general_knowledge"


def test_unresolved_model_output_reports_which_stage_left_the_pair_unknown():
    preferences, schools = _inputs()
    adapter = Adapter({"estimates": [{"school_id": "s1", "preference_id": "p1", "score": 0.8,
                                       "basis": "general_knowledge", "source_quotes": [
                                           {"source_id": "src-1", "excerpt": "invalid claim"}
                                       ]}]})

    result = PreferenceEstimateService(adapter=adapter).estimate(preferences, schools)[0]

    assert result.basis == "unknown"
    assert "驗證" in result.reason
