from build_cases import _check_leakage, build_dev_cases, build_heldout_cases


def test_repeated_large_plan_is_detected():
    example = build_dev_cases()[-1]
    assert _check_leakage([example], [example])


def test_no_family_or_case_crosses_split():
    from build_cases import family_split, family

    all_cases = build_dev_cases() + build_heldout_cases()
    dev, heldout = family_split(all_cases)
    assert dev and heldout
    assert not set(map(family, dev)) & set(map(family, heldout))
    assert sorted(c["id"] for c in dev + heldout) == sorted(c["id"] for c in all_cases)
    assert not _check_leakage(dev, heldout)
