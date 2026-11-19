import json

import pytest

from evals.stats import bootstrap_difference, mcnemar_test, wilson_interval


def test_wilson_full_correct_boundary_matches_hand_calculation():
    # n=4, x=4, z=1.96: center=(1+3.8416/8)/(1+3.8416/4),
    # margin=1.96*sqrt(3.8416/64)/(1+3.8416/4), then clip upper bound to 1.
    lower, upper = wilson_interval(4, 4)

    assert lower == pytest.approx(0.5101, abs=0.0001)
    assert upper == 1.0


def test_wilson_full_incorrect_boundary_matches_hand_calculation():
    # n=4, x=0 uses the same Wilson denominator; center and margin are equal,
    # giving lower=0 and upper=3.8416/(4+3.8416).
    lower, upper = wilson_interval(0, 4)

    assert lower == 0.0
    assert upper == pytest.approx(0.4899, abs=0.0001)


def test_wilson_n_one_and_zero_denominator():
    # For x=1,n=1 the Wilson formula with z=1.96 gives [0.2065,1];
    # at n=0 there is no defined proportion or interval.
    interval = wilson_interval(1, 1)

    assert interval == pytest.approx((0.2065, 1.0), abs=0.0001)
    assert wilson_interval(0, 0) is None


def test_wilson_zero_and_one_proportions_stay_within_unit_interval():
    # Wilson bounds at x=0,n=10 are [0, 3.8416/(10+3.8416)];
    # at x=10,n=10 they reflect around 0.5 to [1-upper,1].
    zero = wilson_interval(0, 10)
    one = wilson_interval(10, 10)

    assert zero == pytest.approx((0.0, 0.2775), abs=0.0001)
    assert one == pytest.approx((0.7225, 1.0), abs=0.0001)


def test_mcnemar_no_discordant_pairs_has_zero_statistic_and_unit_p_value():
    # b=c=0 gives statistic=(0-0)^2/0 defined as 0; no evidence means p=1.
    result = mcnemar_test(0, 0)

    assert result["statistic"] == 0.0
    assert result["p_value"] == 1.0
    assert result["direction"] == "tie"


def test_mcnemar_exact_binomial_probability_and_direction():
    # b=5,c=1 gives statistic=(5-1)^2/6=8/3. Exact two-sided p is
    # 2*(C(6,0)+C(6,1))/2^6 = 14/64 = 0.21875.
    result = mcnemar_test(5, 1)

    assert result["statistic"] == pytest.approx(8 / 3)
    assert result["p_value"] == pytest.approx(14 / 64)
    assert result["direction"] == "A"


def test_mcnemar_swapping_discordant_cells_swaps_direction():
    # The exact test is symmetric in b/c, while the observed direction reverses.
    original = mcnemar_test(5, 1)
    swapped = mcnemar_test(1, 5)

    assert swapped["p_value"] == original["p_value"]
    assert swapped["direction"] == "B"


def test_bootstrap_difference_is_reproducible_with_fixed_seed():
    # For paired deltas [1,1,0,-1], each bootstrap resample is the mean of
    # four draws; an identical seed must produce identical percentile endpoints.
    pairs = [(True, False), (True, False), (True, True), (False, True)]

    first = bootstrap_difference(pairs, resamples=500, seed=17)
    second = bootstrap_difference(pairs, resamples=500, seed=17)

    assert first == second


def test_bootstrap_difference_of_identical_all_correct_pairs_is_point_interval():
    # Every paired difference is 1-1=0, so every resampled mean and both bounds are 0.
    assert bootstrap_difference([(True, True)] * 3, resamples=100, seed=1) == (0.0, 0.0)


def test_bootstrap_difference_without_pairs_is_undefined():
    # No paired observations means no empirical distribution to resample.
    assert bootstrap_difference([]) is None


def test_comparison_of_same_run_reports_observed_no_difference(tmp_path):
    # Two correct + one partial + one incorrect gives 2/4 correct. Unknown and
    # error remain outside that denominator; self-comparison has four paired items.
    from evals.runner import compare_results

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_text(
        json.dumps({"dataset": "grading", "dataset_version": 1}), encoding="utf-8"
    )
    results_path = run_dir / "results.jsonl"
    rows = [
        {"id": "q1", "actual": "correct"},
        {"id": "q2", "actual": "correct"},
        {"id": "q3", "actual": "partial"},
        {"id": "q4", "actual": "incorrect"},
        {"id": "q5", "actual": "unknown"},
        {"id": "q6", "actual": "error"},
    ]
    results_path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8", newline="\n"
    )

    comparison = compare_results(results_path, results_path)

    assert comparison["runs_summary"]["A"]["correct"] == 2
    assert comparison["runs_summary"]["A"]["denominator"] == 4
    assert comparison["runs_summary"]["A"]["unknown"] == 1
    assert comparison["runs_summary"]["A"]["error"] == 1
    assert comparison["paired_n"] == 4
    assert comparison["mcnemar"]["p_value"] == 1.0
    assert comparison["conclusion"].startswith("无差异")
    assert "不足以下结论" in comparison["conclusion"]
    assert comparison["bootstrap_95_difference_A_minus_B"] == (0.0, 0.0)


def test_wilson_bounds_are_clamped_to_the_unit_interval():
    # Regression: the exact algebra gives upper == 1 for x == n and lower == 0
    # for x == 0, but floating point returns 1+1e-16 and -1e-17. Those residues
    # leaked into reports before the bounds were clamped.
    assert wilson_interval(9, 9)[1] == 1.0
    assert wilson_interval(0, 21)[0] == 0.0
    for successes, trials in ((4, 4), (0, 21), (1, 1), (0, 1), (21, 21)):
        low, high = wilson_interval(successes, trials)
        assert 0.0 <= low <= high <= 1.0


def test_comparison_refuses_manifests_without_dataset_identity(tmp_path):
    # Two hand-written manifests that both lack the identity fields would compare
    # None == None and silently produce a comparison of unmatched runs.
    from evals.runner import compare_results

    a_dir = tmp_path / "a"
    b_dir = tmp_path / "b"
    for directory in (a_dir, b_dir):
        directory.mkdir()
        (directory / "manifest.json").write_text("{}", encoding="utf-8")
        (directory / "results.jsonl").write_text(
            json.dumps({"id": "q1", "actual": "correct"}) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    with pytest.raises(ValueError, match="dataset"):
        compare_results(a_dir / "results.jsonl", b_dir / "results.jsonl")

    for directory in (a_dir, b_dir):
        (directory / "manifest.json").write_text(
            json.dumps({"dataset": "grading"}), encoding="utf-8"
        )
    with pytest.raises(ValueError, match="dataset version"):
        compare_results(a_dir / "results.jsonl", b_dir / "results.jsonl")
