"""The report reader: does it recover what the prompt asked a run to write?

These run against the committed 5XFAD genotype report, which is the only
finished genotype-level run in the repository. They are about the reader, not
about 5XFAD: each one asserts a property the genotype prompt demands of any
report, so a second report that breaks one of them has broken the contract.
"""

from __future__ import annotations

import pytest

from strainmech import findings

SLUG = "5xfad_genotype"

pytestmark = pytest.mark.skipif(
    not findings.report_path(SLUG).exists(),
    reason="the 5XFAD genotype report is not in this checkout",
)


@pytest.fixture(scope="module")
def text() -> str:
    return findings.load(SLUG)


@pytest.fixture(scope="module")
def sections(text) -> dict:
    return findings.parse(text)


def test_the_phenotype_catalogue_is_found_and_has_subsections(sections):
    """Section 4 is the catalogue. Without it there are no candidates at all."""
    assert "4" in sections, "the report has no section 4"
    assert len(sections["4"]) > 1


def test_every_subsection_keeps_its_number_and_title(sections):
    for sub in sections["4"]:
        assert sub.id.startswith("4."), sub.id
        assert sub.title, f"{sub.id} has no title"


def test_a_pmid_is_read_whether_or_not_it_is_a_markdown_link():
    """One report writes both `PMID:24709310` and `[PMID: 24709310](...)`.

    Matching only the spaced form drops an arm, which silently turns a
    comparison that could be run today into one that looks impossible. This is
    the bug this regression exists for.
    """
    assert findings.PMID.findall("PMID:24709310") == ["24709310"]
    assert findings.PMID.findall("[PMID: 30595332](https://pubmed...)") == ["30595332"]
    assert findings.PMID.findall("PMID: 1, PMID:2") == ["1", "2"]


def test_the_comparison_grade_is_read_from_the_whole_verdict_not_just_the_bold_part():
    """A run puts its headline in bold and grades the comparison in the sentence
    after. Reading only the bold span calls a graded cross-study contrast
    `not stated`, which understates what the literature already carries."""
    sub = findings.Subsection(id="4.1", title="x")
    sub.verdict = "consistent across backgrounds."
    sub.verdict_context = (
        "**Verdict: `consistent across backgrounds`.** Measured on both. The comparison "
        "is `cross-study`, so it is a lead and not proof of equivalence."
    )
    assert sub.comparison == findings.CROSS_STUDY


def test_a_cross_study_verdict_is_never_read_as_head_to_head(sections):
    for sub in sections["4"]:
        if sub.comparison == findings.HEAD_TO_HEAD:
            assert findings.HEAD_TO_HEAD in (sub.verdict_context or sub.verdict).lower()


def test_the_matrix_is_recovered_with_one_row_per_node(text):
    rows = findings.matrix(text)
    assert len(rows) >= 10
    assert "mechanistic phenotype" in rows[0]


def test_no_cell_of_the_matrix_is_empty(text):
    """The prompt's central demand: an absence of evidence and an evidence of
    absence must stay different marks, and an empty cell loses that."""
    for row in findings.matrix(text):
        for column, cell in row.items():
            assert cell != "", f"{row['mechanistic phenotype']!r} leaves {column!r} empty"


def test_every_matrix_cell_uses_a_mark_the_prompt_defined(text):
    allowed = {"X", "(X)", "–", "-", "?"}
    for row in findings.matrix(text):
        node = row["mechanistic phenotype"]
        for column, cell in row.items():
            if column in ("mechanistic phenotype", "differs"):
                continue
            assert cell in allowed, f"{node!r} marks {column!r} with {cell!r}"


def test_the_two_copies_of_the_matrix_must_agree(text):
    """A report prints the matrix twice. Two different answers is no answer, so
    the reader refuses rather than quietly taking the first."""
    broken = text.replace("| Synaptic Loss | X | X | ? | X | not compared |", "| Synaptic Loss | – | X | ? | X | onset |", 1)
    assert broken != text, "the fixture row moved; update this test"
    with pytest.raises(SystemExit, match="disagree"):
        findings.matrix(broken)


def test_a_report_with_no_matrix_is_refused():
    with pytest.raises(SystemExit, match="no cascade matrix"):
        findings.matrix("## 7. Mechanism links\n\nnothing here.\n")


def test_every_candidate_lands_in_exactly_one_status(sections):
    found = findings.candidates(sections)
    assert found
    assert {c.status for c in found} <= {"ready", "done", "blocked"}


def test_a_candidate_is_ready_only_with_two_arms_and_no_head_to_head(sections):
    """The distinction the exercise turns on: `ready` means the literature can
    already support a comparison that nobody has made."""
    for c in findings.candidates(sections):
        if c.status == "ready":
            assert len(c.arms) >= 2
            assert c.comparison != findings.HEAD_TO_HEAD
        if c.status == "done":
            assert c.comparison == findings.HEAD_TO_HEAD
            assert len(c.arms) >= 2
        if c.status == "blocked":
            assert len(c.arms) < 2


def test_every_arm_carries_at_least_one_paper(sections):
    """An arm with no reference cannot be one side of a comparison: there would
    be nothing for the next study to compare against."""
    for c in findings.candidates(sections):
        for arm in c.arms:
            assert arm.pmids, f"{c.id} has an arm on {arm.background!r} with no PMID"
            assert all(p.isdigit() for p in arm.pmids)


def test_candidates_are_ranked_with_the_runnable_ones_first(sections):
    found = findings.candidates(sections)
    order = [c.status for c in found]
    assert order == sorted(order, key=lambda s: {"ready": 0, "done": 1, "blocked": 2}[s])


def test_same_assay_is_unknown_until_there_are_two_arms(sections):
    for c in findings.candidates(sections):
        if len(c.arms) < 2:
            assert c.same_assay is None
        else:
            assert c.same_assay in (True, False)


def test_the_summary_counts_agree_with_the_candidates(sections):
    got = findings.summary(SLUG)
    assert sum(got["counts"].values()) == len(got["candidates"])
    for status, count in got["counts"].items():
        assert count == sum(1 for c in got["candidates"] if c["status"] == status)


def test_every_arm_names_the_node_it_bears_on_or_says_it_has_none(sections):
    """The catalogue ties each readout to a cascade node, which is the only join
    between the per-phenotype tables and the pathograph."""
    for c in findings.candidates(sections):
        for arm in c.arms:
            assert arm.node, f"{c.id} has an arm on {arm.background!r} naming no mechanism step"


def test_arms_of_one_phenotype_may_land_on_different_nodes(sections):
    """A readout on a panel of backgrounds can bear on a later node than the same
    assay on one background, so a node's arms cannot be counted per phenotype."""
    spread = [c for c in findings.candidates(sections) if len({a.node for a in c.arms}) > 1]
    assert spread, "expected at least one phenotype whose arms name different nodes"


def test_an_unplaced_finding_never_makes_a_node_ready():
    """A finding that states no background cannot be one side of a comparison
    between backgrounds, which is why the matrix keeps that column apart."""
    rows = [{"mechanistic phenotype": "N", "A": "X", "B": "?", "unplaced": "X", "differs": "not compared"}]
    assert findings.node_status(rows, [])[0]["status"] == "blocked"


def test_two_placed_backgrounds_with_no_comparison_are_ready():
    rows = [{"mechanistic phenotype": "N", "A": "X", "B": "X", "unplaced": "?", "differs": "not compared"}]
    got = findings.node_status(rows, [])[0]
    assert got["status"] == "ready"
    assert got["backgrounds_with_readout"] == 2


def test_any_verdict_but_not_compared_counts_as_done():
    for differs in ("magnitude", "onset", "no (compared)", "magnitude / onset"):
        rows = [{"mechanistic phenotype": "N", "A": "X", "B": "?", "unplaced": "?", "differs": differs}]
        assert findings.node_status(rows, [])[0]["status"] == "done", differs


def test_a_node_carries_the_papers_its_arms_came_from(sections, text):
    """The point of `ready`: somebody can go and read both sides today."""
    got = findings.node_status(findings.matrix(text), findings.candidates(sections))
    with_papers = [n for n in got if n["pmids"]]
    assert with_papers, "no node picked up any paper from the catalogue"
    for node in with_papers:
        assert all(p.isdigit() for p in node["pmids"].replace(" ", "").split(","))


def test_every_node_of_the_matrix_gets_exactly_one_status(sections, text):
    rows = findings.matrix(text)
    got = findings.node_status(rows, findings.candidates(sections))
    assert len(got) == len(rows)
    assert {n["status"] for n in got} <= {"ready", "done", "blocked"}
    assert [n["node"] for n in got] == [r["mechanistic phenotype"] for r in rows]


def test_a_node_names_the_catalogue_entries_that_cover_it(sections, text):
    """The join a reader follows from a node to the papers behind it. Not every
    node has one: the matrix carries the whole cascade, the catalogue only the
    phenotypes somebody published a readout for."""
    got = findings.node_status(findings.matrix(text), findings.candidates(sections))
    known = {c.id for c in findings.candidates(sections)}
    covered = [n for n in got if n["catalogue_ids"]]
    assert covered, "no node was tied back to a catalogue entry"
    for node in covered:
        for entry in node["catalogue_ids"].split(", "):
            assert entry in known, f"{node['node']!r} names unknown catalogue entry {entry!r}"
    assert any(not n["catalogue_ids"] for n in got), (
        "expected at least one node the catalogue never covers, which is why the "
        "link to it has to be optional"
    )


def test_a_node_with_papers_always_names_where_they_came_from(sections, text):
    got = findings.node_status(findings.matrix(text), findings.candidates(sections))
    for node in got:
        if node["pmids"]:
            assert node["catalogue_ids"], f"{node['node']!r} has papers from nowhere"


def test_a_grade_a_verdict_denies_is_not_a_grade_it_claims():
    """A verdict names a grade as often to rule it out as to claim it. Reading
    "the licence does not extend to cross-study contrasts" as a cross-study
    comparison turns a report's negative into a finding, which is the one thing
    the prompt's grading exists to prevent."""
    denied = findings.Subsection(
        id="4.3",
        title="Transgene expression",
        verdict="one background panel only, and within it compared and the same.",
        verdict_context=(
            "verdict: one background panel only, and within it compared and the same. "
            "it has not been measured on the b6;sjl strain, so the licence does not "
            "extend to cross-study contrasts between the two mmrrc strains."
        ),
    )
    assert denied.comparison == findings.NOT_STATED

    claimed = findings.Subsection(
        id="4.1",
        title="Soluble Abeta",
        verdict_context=(
            "verdict: consistent across backgrounds. the comparison is cross-study, so "
            "it is a lead and not proof: no single study measured both backgrounds."
        ),
    )
    assert claimed.comparison == findings.CROSS_STUDY


def test_a_catalogue_entry_is_split_per_node(sections, text):
    """An entry whose arms land on two nodes answers for both, and a status only
    one of them earned would otherwise be read off the other."""
    rows = findings.matrix(text)
    found = findings.candidates(sections)
    split = findings.by_node(found, rows)

    spread = [c for c in found if len({a.node for a in c.arms}) > 1]
    assert spread, "expected an entry whose arms name different nodes"
    for entry in spread:
        parts = [c for c in split if c.id.startswith(entry.id)]
        assert len(parts) == len({a.node for a in entry.arms})
        assert {c.id for c in parts} != {entry.id}, "a split entry keeps its bare id"


def test_every_split_part_answers_for_exactly_one_node(sections, text):
    for c in findings.by_node(findings.candidates(sections), findings.matrix(text)):
        assert len({a.node for a in c.arms}) <= 1, f"{c.id} still spans nodes"
        if c.arms:
            assert c.node == c.arms[0].node


def test_splitting_keeps_every_arm_exactly_once(sections, text):
    found = findings.candidates(sections)
    split = findings.by_node(found, findings.matrix(text))
    assert sum(len(c.arms) for c in split) == sum(len(c.arms) for c in found)
    assert len({c.id for c in split}) == len(split), "two parts share an id"


def test_an_entry_on_one_node_keeps_its_id(sections, text):
    """References to an entry have to survive the split, or every link that
    names one breaks the moment another entry gains a second node."""
    found = findings.candidates(sections)
    split = findings.by_node(found, findings.matrix(text))
    single = {c.id for c in found if len({a.node for a in c.arms}) <= 1}
    assert single & {c.id for c in split} == single


def test_a_split_part_is_graded_by_the_matrix_not_by_its_arm_count():
    """A panel study that compares 23 backgrounds inside one paper is one arm
    here and a comparison there. Counting arms calls that node blocked while the
    report calls it settled, so the matrix decides `done`."""
    arm = findings.Arm(background="BXD F1 panel", pmids=["30595332"], node="N")
    entry = findings.Candidate(
        id="4.3", phenotype="Transgene expression", status="blocked",
        comparison=findings.NOT_STATED, arms=[arm],
    )
    rows = [{"mechanistic phenotype": "N", "A": "X", "B": "X", "unplaced": "?",
             "differs": "no (compared)"}]
    assert findings.by_node([entry], rows)[0].status == "done"


def test_a_part_the_matrix_never_compared_cannot_keep_a_head_to_head_grade():
    """The verdict grades the entry, not the part. A part on a node nobody
    compared did not earn head-to-head, and saying it did would report a
    background effect that no study measured."""
    arms = [
        findings.Arm(background="mixed", pmids=["17021169"], node="N"),
        findings.Arm(background="congenic", pmids=["34654824"], node="N"),
    ]
    entry = findings.Candidate(
        id="4.2", phenotype="Plaque deposition", status="done",
        comparison=findings.HEAD_TO_HEAD, arms=arms,
    )
    rows = [{"mechanistic phenotype": "N", "A": "X", "B": "X", "unplaced": "?",
             "differs": "not compared"}]
    got = findings.by_node([entry], rows)[0]
    assert got.status == "ready"
    assert got.comparison == findings.CROSS_STUDY

    lone = findings.by_node([findings.Candidate(
        id="4.2", phenotype="Plaque deposition", status="done",
        comparison=findings.HEAD_TO_HEAD, arms=arms[:1],
    )], rows)[0]
    assert lone.status == "blocked"
    assert lone.comparison == findings.NOT_STATED


def test_a_node_and_the_entry_it_links_to_never_disagree(sections, text):
    """The point of the split. A reader who follows a node to its catalogue row
    must not find the row calling settled what the node called open."""
    rows = findings.matrix(text)
    split = findings.by_node(findings.candidates(sections), rows)
    status_of = {c.id: c.status for c in split}
    for node in findings.node_status(rows, split):
        for entry in filter(None, node["catalogue_ids"].split(", ")):
            assert status_of[entry] == node["status"], (
                f"node {node['node']!r} is {node['status']} but entry {entry} is "
                f"{status_of[entry]}"
            )


def test_a_node_covered_at_all_is_covered_by_one_entry(sections, text):
    """Once entries are split per node, a node's papers come from a single row,
    so a link from the graph has one place to go."""
    rows = findings.matrix(text)
    split = findings.by_node(findings.candidates(sections), rows)
    for node in findings.node_status(rows, split):
        entries = [e for e in node["catalogue_ids"].split(", ") if e]
        assert len(entries) <= 1, f"{node['node']!r} is covered by {entries}"


def test_a_missing_report_is_refused_by_name():
    with pytest.raises(SystemExit, match="no report at"):
        findings.load("no_such_spec")
