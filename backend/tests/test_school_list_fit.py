from exangent.domain.models import Candidate, ProfileFacts
from exangent.domain.school_list_fit import evaluate_school_list_fit


def school(language: str = "", notes: str = "") -> Candidate:
    return Candidate(
        id="c-1", name="Example University", document_id="pdf-1", source_page=4,
        source_filename="116exchangeschoollist-1022.pdf", country="Czech",
        language_text=language, notes_text=notes, home_reviewed=True,
    )


def test_pdf_b2_and_toeic_reference_give_preliminary_match_without_claiming_host_acceptance():
    result = evaluate_school_list_fit(
        school("B2 in English"), ProfileFacts(major="資管系", language_tests=[{"exam": "TOEIC", "score": 855}]),
    )
    assert result.status == "met"
    assert result.source_page == 4
    assert any("B2" in check.reason and "TOEIC" in check.reason for check in result.checks)
    assert any("參照" in warning for warning in result.warnings)


def test_pdf_suitability_note_is_not_a_major_restriction():
    result = evaluate_school_list_fit(school(notes="適合管院學生申請"), ProfileFacts(major="資管系"))
    assert result.status == "met"
    assert any("適合" in check.reason for check in result.checks)


def test_unresolved_explicit_major_restriction_remains_unknown():
    result = evaluate_school_list_fit(school(notes="限科系"), ProfileFacts(major="資管系"))
    assert result.status == "unknown"


def test_explicit_toeic_threshold_uses_same_exam_score():
    result = evaluate_school_list_fit(
        school("TOEIC 800"), ProfileFacts(language_tests=[{"exam": "TOEIC", "score": 855}]),
    )
    assert result.status == "met"
    assert any("855" in check.reason for check in result.checks)


def test_degree_limit_is_checked_separately_from_preferences():
    result = evaluate_school_list_fit(school(notes="限大學部學生"), ProfileFacts(degree="碩士"))
    assert result.status == "unmet"
    assert next(check for check in result.checks if check.field == "degree").status == "unmet"


def test_faculty_limit_without_reliable_mapping_stays_unknown():
    result = evaluate_school_list_fit(school(notes="限管院學生申請"), ProfileFacts(major="資管系"))
    assert result.status == "unknown"


def test_bilingual_course_requirements_keep_a_course_warning():
    result = evaluate_school_list_fit(
        school("For courses taught in German CEFR B2; for international Program English CEFR B2"),
        ProfileFacts(language_tests=[{"exam": "TOEIC", "score": 855}]),
    )
    assert result.status == "met"
    assert any("德文與英文授課" in warning for warning in result.warnings)


def test_different_bilingual_levels_are_not_assigned_to_english():
    result = evaluate_school_list_fit(
        school("German CEFR C1 or English CEFR B2"),
        ProfileFacts(language_tests=[{"exam": "TOEIC", "score": 855}]),
    )
    assert next(check for check in result.checks if check.field == "language").status == "unknown"


def test_negative_major_note_is_not_a_positive_match():
    result = evaluate_school_list_fit(school(notes="不接受資管系"), ProfileFacts(major="資管系"))
    assert result.status == "unknown"
    assert next(check for check in result.checks if check.field == "major").status == "unknown"


def test_toefl_variants_and_score_scales_are_not_mixed():
    result = evaluate_school_list_fit(
        school("TOEFL iBT 80"), ProfileFacts(language_tests=[
            {"exam": "TOEFL ITP", "score": 600},
            {"exam": "TOEFL iBT", "score": 5, "score_scale": "1-6"},
        ]),
    )
    assert next(check for check in result.checks if check.field == "language").status == "unknown"


def test_ambiguous_cefr_band_does_not_use_the_lower_threshold():
    result = evaluate_school_list_fit(
        school("English B1/B2 CEFR"), ProfileFacts(language_levels=[{"language": "English", "level": "B1"}]),
    )
    assert next(check for check in result.checks if check.field == "language").status == "unknown"


def test_another_language_option_prevents_false_exclusion():
    result = evaluate_school_list_fit(
        school("B2 in English or French"),
        ProfileFacts(language_levels=[{"language": "English", "level": "B1"},
                                      {"language": "French", "level": "B2"}]),
    )
    assert next(check for check in result.checks if check.field == "language").status == "unknown"


def test_program_restriction_is_considered_when_pdf_row_uses_that_field():
    candidate = school()
    candidate.program = "限管院學生申請"
    result = evaluate_school_list_fit(candidate, ProfileFacts(major="資管系"))
    assert next(check for check in result.checks if check.field == "major").status == "unknown"


def test_unparsed_year_restriction_is_visible_as_pending():
    result = evaluate_school_list_fit(school(notes="限大三以上及碩士生申請"), ProfileFacts(degree="學士", year=2))
    assert result.status == "unknown"
    assert any("年級限制" in check.reason for check in result.checks)
