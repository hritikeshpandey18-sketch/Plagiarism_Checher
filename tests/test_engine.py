"""Detection quality: what is found, what is ignored, and how it is scored."""

import pytest

from plagcheck.engine import check, cross_check
from plagcheck.extract import from_text
from plagcheck.matcher import Config


def passages_text(result):
    q = result.query.tokens
    return [(p.kind, q.text[q.spans[p.q_start][0]:q.spans[p.q_end - 1][1]]) for p in result.passages]


@pytest.fixture
def essay_result(essay_text, sources):
    return check(from_text("essay", essay_text), sources)


def test_finds_each_kind_of_copying(essay_result):
    found = passages_text(essay_result)
    kinds = {k for k, _ in found}
    assert kinds == {"exact", "near", "paraphrase"}
    texts = " ".join(t for _, t in found)
    assert "replacement of vegetation and moist soil" in texts  # verbatim
    assert "energy released by air conditioning alone" in texts  # near-verbatim
    assert "absorbed rainwater and released it slowly" in texts  # paraphrase
    assert "particul" in texts and "heat str" in texts  # disguised with tricks


def test_original_quoted_and_reference_text_not_flagged(essay_result):
    texts = " ".join(t for _, t in passages_text(essay_result))
    assert "pavement outside my building" not in texts
    assert "relying on any single solution" not in texts  # quoted + cited
    assert "Cooling the City" not in texts  # bibliography
    assert "bus depot" not in texts


def test_scores_are_consistent(essay_result):
    r = essay_result
    assert 0.4 < r.similarity < 0.7 and r.level == "high"
    assert sum(s.share for s in r.sources) == pytest.approx(r.similarity)
    assert sum(r.by_kind.values()) == pytest.approx(r.similarity)
    assert [s.doc.name for s in r.sources] == ["urban_heat_islands.txt", "green_roofs.txt"]
    assert r.sources_checked == 3  # coffee_history compared, nothing found
    assert r.sources[0].share > r.sources[1].share
    for s in r.sources:
        assert s.overlap >= s.share and 0 < s.source_coverage <= 1


def test_quotes_and_references_can_be_included(essay_text, sources):
    r = check(from_text("essay", essay_text), sources,
              Config(exclude_quotes=False, exclude_references=False))
    assert "relying on any single solution" in " ".join(t for _, t in passages_text(r))


def test_unrelated_text_scores_zero(sources):
    text = ("Volcanoes form where molten rock rises through cracks in the crust. Some erupt "
            "violently while others release lava slowly over many years, building wide shield "
            "shapes that can cover hundreds of square kilometres of land.")
    r = check(from_text("volcano", text), sources)
    assert r.similarity == 0 and r.sources == [] and r.level == "none"


def test_common_short_phrases_are_not_flagged(sources):
    text = ("In this essay I will argue that on the other hand the results are clear. "
            "As a result of this, at the end of the day, it is important to note that "
            "the city is warmer.")
    assert check(from_text("x", text), sources).similarity == 0


def test_identical_document_is_100_percent(sources):
    src = sources[0]
    r = check(from_text("copy", src.text), [src])
    assert r.similarity == pytest.approx(1.0) and r.by_kind["exact"] == pytest.approx(1.0)


def test_document_is_not_compared_with_itself(sources):
    r = check(sources[0], sources)
    assert sources[0].name not in [s.doc.name for s in r.sources]


def test_template_text_is_excluded(sources):
    src = sources[1]  # green roofs
    first_paragraph = src.text.split("\n\n")[1]
    r_plain = check(from_text("q", first_paragraph), [src])
    r_tmpl = check(from_text("q", first_paragraph), [src], templates=[from_text("t", first_paragraph)])
    assert r_plain.similarity > 0.9
    assert r_tmpl.similarity == 0 and r_tmpl.template_words > 0


def test_min_words_controls_sensitivity(sources):
    src = sources[0]  # coffee history
    text = "My report notes that coffee houses became important centres in many towns."
    assert check(from_text("q", text), [src], Config(min_words=8)).similarity == 0
    assert check(from_text("q", text), [src], Config(min_words=5)).similarity > 0


def test_paraphrase_tier_can_be_disabled(essay_text, sources):
    r = check(from_text("essay", essay_text), sources, Config(paraphrase=False))
    assert r.by_kind["paraphrase"] == 0 and r.similarity > 0.3


def test_cross_check_finds_the_copied_pair_and_ignores_the_shared_question():
    question = ("Assignment 3. In no more than 200 words, explain why the water cycle matters "
                "for agriculture and describe one way farmers can use water more efficiently.")
    answers = [
        "Farming depends on rain arriving at the right time. Evaporation from oceans forms "
        "clouds that later fall as rain on fields, refilling rivers and the ground water.",
        "Without the water cycle there would be no fresh water for crops at all, so farmers "
        "collect rain from roofs in tanks for the dry months.",
        "Farming depends on rain arriving at the right time. Evaporation from oceans forms "
        "clouds that later fall as rain on the fields, refilling rivers and groundwater.",
        "Crops need a steady supply of water. Mulching keeps soil moist and shaded.",
        "Soil moisture sensors let farmers water only when the ground is actually dry.",
    ]
    docs = [from_text(f"s{i}", f"{question}\n\n{a}") for i, a in enumerate(answers)]
    r = cross_check(docs)
    assert r.shared_boilerplate_ngrams > 0
    assert len(r.pairs) == 1
    pair = r.pairs[0]
    assert {pair.a, pair.b} == {0, 2} and pair.similarity > 0.3
