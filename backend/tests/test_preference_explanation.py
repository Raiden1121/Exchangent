from exangent.domain.exploration_ranking import PreferenceMatch, RankingCitation


def test_personalized_explanation_keeps_supported_sentence_and_citation():
    from exangent.services.preference_explanation import PreferenceExplanationService

    citation = RankingCitation(source_id="city-index:Lyon", source_type="city_web",
                               title="Licensed index", excerpt="Lyon: 45; NYC = 100; 2026-11",
                               url="https://licensed.example.org/lyon")
    match = PreferenceMatch(preference_id="cost", key="lifestyle", value="生活費用不要太高",
                            status="matched", explanation="相對物價指標 45，較符合需求。",
                            citations=[citation], contribution=1, metric="city_price_index")

    class Generator:
        def explain(self, school_name, matches):
            assert school_name == "Example University"
            assert matches[0]["citations"][0]["source_id"] == "city-index:Lyon"
            return {"sentences": [{"text": "相對物價指標 45，這次比較較符合你的生活費偏好。",
                                   "citation_ids": ["city-index:Lyon"]}]}

    result = PreferenceExplanationService(generator=Generator()).explain("Example University", [match])
    assert result.status == "ready"
    assert result.sentences[0].citation_ids == ["city-index:Lyon"]


def test_personalized_explanation_rejects_unsourced_number():
    from exangent.services.preference_explanation import PreferenceExplanationService

    citation = RankingCitation(source_id="city-index:Lyon", source_type="city_web",
                               title="Licensed index", excerpt="Lyon: 45; NYC = 100; 2026-11")
    match = PreferenceMatch(preference_id="cost", key="lifestyle", value="生活費用不要太高",
                            status="matched", explanation="相對物價指標 45。", citations=[citation])

    class Generator:
        def explain(self, *_args):
            return {"sentences": [{"text": "每月只要 900 歐元，申請資格已符合。",
                                   "citation_ids": ["city-index:Lyon"]}]}

    result = PreferenceExplanationService(generator=Generator()).explain("Example University", [match])
    assert result.status == "insufficient"
    assert result.sentences == []


def test_city_index_cannot_be_described_as_monthly_spending():
    from exangent.services.preference_explanation import PreferenceExplanationService

    citation = RankingCitation(source_id="city-index:Lyon", source_type="city_web",
                               title="Licensed index", excerpt="Lyon: 45; NYC = 100; 2026-11")
    match = PreferenceMatch(preference_id="cost", key="lifestyle", value="生活費用不要太高",
                            status="matched", explanation="相對物價指標 45。", citations=[citation],
                            metric="city_price_index")

    class Generator:
        def explain(self, *_args):
            return {"sentences": [{"text": "每月花費 45 歐元。", "citation_ids": ["city-index:Lyon"]}]}

    result = PreferenceExplanationService(generator=Generator()).explain("Example University", [match])
    assert result.status == "insufficient"


def test_personalized_explanation_rejects_reversed_comparison():
    from exangent.services.preference_explanation import PreferenceExplanationService

    citation = RankingCitation(source_id="city-index:Lyon", source_type="city_web",
                               title="Licensed index", excerpt="Lyon: 45; NYC = 100; 2026-11")
    match = PreferenceMatch(preference_id="cost", key="lifestyle", value="生活費用不要太高",
                            status="matched", explanation="數值越低越符合這項偏好。",
                            citations=[citation], contribution=1, metric="city_price_index")

    class Generator:
        def explain(self, *_args):
            return {"sentences": [{"text": "這所學校的物價較貴，指標是 45。",
                                   "citation_ids": ["city-index:Lyon"]}]}

    result = PreferenceExplanationService(generator=Generator()).explain("Example University", [match])
    assert result.status == "insufficient"


def test_number_must_be_supported_by_its_own_citation():
    from exangent.services.preference_explanation import PreferenceExplanationService

    cheaper = RankingCitation(source_id="city-index:Lyon", source_type="city_web",
                              title="Lyon index", excerpt="Lyon: 45; NYC = 100; 2026-11")
    other = RankingCitation(source_id="route:school", source_type="general_web",
                            title="Route", excerpt="Main campus to airport: 35 minutes (2026).")
    matches = [
        PreferenceMatch(preference_id="cost", key="lifestyle", value="低物價", status="matched",
                        explanation="指標 45", citations=[cheaper], metric="city_price_index"),
        PreferenceMatch(preference_id="route", key="transport", value="機場近", status="matched",
                        explanation="交通 35 分鐘", citations=[other], metric="transit_minutes"),
    ]

    class Generator:
        def explain(self, *_args):
            return {"sentences": [{"text": "物價指標 35。", "citation_ids": ["city-index:Lyon"]}]}

    assert PreferenceExplanationService(generator=Generator()).explain("Example University", matches).status == "insufficient"


def test_city_index_cannot_gain_currency_unit_from_llm():
    from exangent.services.preference_explanation import PreferenceExplanationService

    citation = RankingCitation(source_id="index", source_type="city_web", title="Index",
                               excerpt="Lyon: 45; NYC = 100; 2026-11")
    match = PreferenceMatch(preference_id="cost", key="lifestyle", value="生活費低", status="matched",
                            explanation="相對物價指標 45", citations=[citation], metric="city_price_index")

    class Generator:
        def explain(self, *_args):
            return {"sentences": [{"text": "物價為 45 歐元。", "citation_ids": ["index"]}]}

    assert PreferenceExplanationService(generator=Generator()).explain("Example University", [match]).status == "insufficient"


def test_explanation_rejects_airport_not_in_cited_route():
    from exangent.services.preference_explanation import PreferenceExplanationService

    citation = RankingCitation(source_id="route", source_type="general_web", title="Route",
                               excerpt="Main campus to Paris Airport: 35 minutes by train (2026).")
    match = PreferenceMatch(preference_id="route", key="transport", value="機場近", status="matched",
                            explanation="到 Paris Airport 搭火車約 35 分鐘", citations=[citation],
                            metric="transit_minutes")

    class Generator:
        def explain(self, *_args):
            return {"sentences": [{"text": "到 Lyon Airport 搭火車約 35 分鐘。",
                                   "citation_ids": ["route"]}]}

    assert PreferenceExplanationService(generator=Generator()).explain("Example University", [match]).status == "insufficient"
