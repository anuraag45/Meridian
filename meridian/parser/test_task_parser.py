"""
meridian/parser/test_task_parser.py
--------------------------------------
Pytest unit tests for ``task_parser._parse_source``.

All sample markdown strings are defined inline — no external files required.
The samples are deliberately derived from the real Antigravity-generated
task.md formats observed across live conversations:

  - Flat root-level items only (no title, no sections) — style of ba461c21
  - Titled + section headings + flat items — style of 412495e7
  - Titled + nested items + bold lead-ins — style of 629c142d / 9008b3dd
  - Deeply nested items with markdown links — style of 9008b3dd
  - In-progress [/] marker — style of ba461c21

Run with::

    pytest meridian/parser/test_task_parser.py -v
"""

from __future__ import annotations

import dataclasses

import pytest

from meridian.parser.task_parser import (
    TaskChecklist,
    TaskItem,
    TaskSection,
    TaskStatus,
    _parse_source,
)


# ---------------------------------------------------------------------------
# Inline sample markdown strings
# ---------------------------------------------------------------------------

# Minimal: no title, no sections, root-level flat items only (ba461c21 style)
FLAT_NO_TITLE_MD = """\
- [x] Task 1: Environment & Config Hardening
- [x] Task 2: Provider Abstraction Layer
- [/] Task 3: Database Schema Migrations
- [ ] Task 4: Test Suite Updates
"""

# Title + section headings + flat items underneath (412495e7 style)
SECTIONED_MD = """\
# UI Overhaul Checklist

## styles.css
- [x] Remove backdrop-filter from topbar
- [x] Add .btn-success (filled green)
- [ ] Manual visual check: canvas

## hr.js
- [x] Replace btn-outline on Approve button
- [ ] Manual check: HR Leaves tab
"""

# Title + nested items + bold lead-ins (629c142d / f0bf1218 style)
NESTED_BOLD_MD = """\
# S3 Backup Hardening Checklist

- [x] **Checkpoint 1: Env Template Updates**
  - [x] Add S3 variables to `.env.example`

- [x] **Checkpoint 2: Backup Script Refactoring**
  - [x] Update `bin/backup.sh` to upload to S3
  - [x] Implement GFS rotation rules

- [ ] **Checkpoint 3: Restore Script**
  - [ ] Support downloading remote S3 backups
"""

# Deeply nested items with markdown links in text (9008b3dd style)
DEEP_NESTED_MD = """\
# Level 2 Factory Reset

- [x] Apply Path Corrections in `scratch/` Scripts
    - [x] Modify [run_postgres_test.ps1](file:///c:/project/scratch/run_postgres_test.ps1)
    - [x] Modify [inspect_chain.ps1](file:///c:/project/scratch/inspect_chain.ps1)
- [x] Reset JSON Database Collections
    - [x] `database/app_data/assets.json`
    - [x] `database/app_data/employees.json`
- [ ] Perform Post-Reset Validation
    - [ ] Run automated regression test suite
"""

# Empty file
EMPTY_MD = ""

# Only a title, no tasks
TITLE_ONLY_MD = """\
# My Task List

Some description text here with no tasks.
"""


# ---------------------------------------------------------------------------
# TestStatusParsing
# ---------------------------------------------------------------------------


class TestStatusParsing:
    """All three status markers are decoded to the correct TaskStatus."""

    def test_done_lowercase_x(self):
        plan = _parse_source("- [x] Completed item\n")
        item = plan.all_items_flat[0]
        assert item.status == TaskStatus.DONE

    def test_done_uppercase_x(self):
        plan = _parse_source("- [X] Also done\n")
        item = plan.all_items_flat[0]
        assert item.status == TaskStatus.DONE

    def test_in_progress_slash(self):
        plan = _parse_source("- [/] In progress item\n")
        item = plan.all_items_flat[0]
        assert item.status == TaskStatus.IN_PROGRESS

    def test_pending_space(self):
        plan = _parse_source("- [ ] Not started\n")
        item = plan.all_items_flat[0]
        assert item.status == TaskStatus.PENDING

    def test_status_enum_values(self):
        assert TaskStatus.DONE.value == "done"
        assert TaskStatus.IN_PROGRESS.value == "in_progress"
        assert TaskStatus.PENDING.value == "pending"


# ---------------------------------------------------------------------------
# TestTitleExtraction
# ---------------------------------------------------------------------------


class TestTitleExtraction:
    """Title is extracted from the first h1, or left empty."""

    def test_no_title_when_no_h1(self):
        plan = _parse_source(FLAT_NO_TITLE_MD)
        assert plan.title == ""

    def test_title_from_h1(self):
        plan = _parse_source(SECTIONED_MD)
        assert plan.title == "UI Overhaul Checklist"

    def test_title_nested_format(self):
        plan = _parse_source(NESTED_BOLD_MD)
        assert plan.title == "S3 Backup Hardening Checklist"

    def test_title_only_file(self):
        plan = _parse_source(TITLE_ONLY_MD)
        assert plan.title == "My Task List"
        # No task items despite having text
        assert plan.all_items_flat == []


# ---------------------------------------------------------------------------
# TestFlatRootItems (ba461c21 style)
# ---------------------------------------------------------------------------


class TestFlatRootItems:
    """Flat items with no sections go into a single root section."""

    @pytest.fixture(scope="class")
    @classmethod
    def plan(cls) -> TaskChecklist:
        return _parse_source(FLAT_NO_TITLE_MD)

    def test_single_root_section(self, plan):
        assert len(plan.sections) == 1
        assert plan.sections[0].title == ""

    def test_item_count(self, plan):
        assert len(plan.sections[0].items) == 4

    def test_statuses_in_order(self, plan):
        items = plan.sections[0].items
        assert items[0].status == TaskStatus.DONE
        assert items[1].status == TaskStatus.DONE
        assert items[2].status == TaskStatus.IN_PROGRESS
        assert items[3].status == TaskStatus.PENDING

    def test_text_stripped_of_marker(self, plan):
        items = plan.sections[0].items
        assert items[0].text == "Task 1: Environment & Config Hardening"
        assert items[2].text == "Task 3: Database Schema Migrations"

    def test_no_children_on_flat_items(self, plan):
        for item in plan.sections[0].items:
            assert item.children == []

    def test_all_depth_zero(self, plan):
        for item in plan.sections[0].items:
            assert item.depth == 0


# ---------------------------------------------------------------------------
# TestSectionedFormat (412495e7 style)
# ---------------------------------------------------------------------------


class TestSectionedFormat:
    """Section headings partition items into named groups."""

    @pytest.fixture(scope="class")
    @classmethod
    def plan(cls) -> TaskChecklist:
        return _parse_source(SECTIONED_MD)

    def test_section_count(self, plan):
        assert len(plan.sections) == 2

    def test_section_titles(self, plan):
        assert plan.sections[0].title == "styles.css"
        assert plan.sections[1].title == "hr.js"

    def test_items_per_section(self, plan):
        assert len(plan.sections[0].items) == 3
        assert len(plan.sections[1].items) == 2

    def test_pending_item_in_first_section(self, plan):
        pending = [i for i in plan.sections[0].items if i.status == TaskStatus.PENDING]
        assert len(pending) == 1
        assert "Manual visual check" in pending[0].text

    def test_counts_summary(self, plan):
        c = plan.counts
        assert c["total"] == 5
        assert c["done"] == 3
        assert c["pending"] == 2
        assert c["in_progress"] == 0


# ---------------------------------------------------------------------------
# TestNestedWithBoldLeadIns (629c142d style)
# ---------------------------------------------------------------------------


class TestNestedWithBoldLeadIns:
    """Nested items and bold lead-ins are correctly parsed."""

    @pytest.fixture(scope="class")
    @classmethod
    def plan(cls) -> TaskChecklist:
        return _parse_source(NESTED_BOLD_MD)

    def test_top_level_item_count(self, plan):
        root = plan.sections[0]
        assert len(root.items) == 3

    def test_bold_marker_preserved_in_text(self, plan):
        first = plan.sections[0].items[0]
        assert "**Checkpoint 1" in first.text or "Checkpoint 1" in first.text

    def test_children_attached_to_parent(self, plan):
        first = plan.sections[0].items[0]
        assert len(first.children) == 1
        assert "env.example" in first.children[0].text or ".env.example" in first.children[0].text

    def test_second_parent_has_two_children(self, plan):
        second = plan.sections[0].items[1]
        assert len(second.children) == 2

    def test_pending_parent_has_pending_children(self, plan):
        third = plan.sections[0].items[2]
        assert third.status == TaskStatus.PENDING
        assert all(c.status == TaskStatus.PENDING for c in third.children)

    def test_child_depth_is_one(self, plan):
        for item in plan.sections[0].items:
            for child in item.children:
                assert child.depth == 1

    def test_all_items_flat_count(self, plan):
        # 3 parents + 1+2+1 children = 7
        assert len(plan.all_items_flat) == 7


# ---------------------------------------------------------------------------
# TestDeepNestedWithLinks (9008b3dd style)
# ---------------------------------------------------------------------------


class TestDeepNestedWithLinks:
    """Deeply nested items with markdown links in text."""

    @pytest.fixture(scope="class")
    @classmethod
    def plan(cls) -> TaskChecklist:
        return _parse_source(DEEP_NESTED_MD)

    def test_title(self, plan):
        assert plan.title == "Level 2 Factory Reset"

    def test_top_level_items(self, plan):
        root = plan.sections[0]
        assert len(root.items) == 3

    def test_markdown_link_preserved_in_text(self, plan):
        first = plan.sections[0].items[0]
        child = first.children[0]
        # The markdown link should survive in the text field.
        assert "[run_postgres_test.ps1]" in child.text
        assert "file:///" in child.text

    def test_child_counts(self, plan):
        items = plan.sections[0].items
        assert len(items[0].children) == 2  # two script files
        assert len(items[1].children) == 2  # two json files
        assert len(items[2].children) == 1  # one validation step

    def test_all_done_except_last_parent_and_child(self, plan):
        flat = plan.all_items_flat
        pending = [i for i in flat if i.status == TaskStatus.PENDING]
        done = [i for i in flat if i.status == TaskStatus.DONE]
        # DEEP_NESTED_MD: 2 done parents + 4 done children = 6 done
        # 1 pending parent ("Post-Reset Validation") + 1 pending child = 2 pending
        assert len(pending) == 2
        assert len(done) == 6


# ---------------------------------------------------------------------------
# TestEdgeCases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    """Empty files and edge inputs are handled without raising."""

    def test_empty_string_returns_one_empty_section(self):
        plan = _parse_source(EMPTY_MD)
        assert plan.title == ""
        assert len(plan.sections) == 1
        assert plan.sections[0].items == []

    def test_title_only_no_tasks(self):
        plan = _parse_source(TITLE_ONLY_MD)
        assert plan.all_items_flat == []
        assert plan.counts["total"] == 0

    def test_non_task_bullets_are_ignored(self):
        # Plain bullets without status markers should not appear as TaskItems.
        md = """\
# My List

- Regular bullet without status marker
- [x] Actual task item
"""
        plan = _parse_source(md)
        flat = plan.all_items_flat
        assert len(flat) == 1
        assert flat[0].status == TaskStatus.DONE

    def test_counts_all_zeros_on_empty_list(self):
        plan = _parse_source(EMPTY_MD)
        c = plan.counts
        assert c["total"] == 0
        assert c["done"] == 0
        assert c["in_progress"] == 0
        assert c["pending"] == 0


# ---------------------------------------------------------------------------
# TestDataclassContract
# ---------------------------------------------------------------------------


class TestDataclassContract:
    """TaskChecklist, TaskSection, and TaskItem can be round-tripped via asdict."""

    def test_asdict_is_json_serialisable(self):
        import json

        plan = _parse_source(NESTED_BOLD_MD)
        # TaskStatus is a str-Enum so it serialises directly to a string.
        d = dataclasses.asdict(plan)
        serialised = json.dumps(d)
        assert "S3 Backup Hardening Checklist" in serialised

    def test_task_item_fields_present(self):
        plan = _parse_source(FLAT_NO_TITLE_MD)
        item = plan.all_items_flat[0]
        assert hasattr(item, "text")
        assert hasattr(item, "status")
        assert hasattr(item, "depth")
        assert hasattr(item, "children")

    def test_in_progress_survives_asdict(self):
        import json

        plan = _parse_source(FLAT_NO_TITLE_MD)
        d = dataclasses.asdict(plan)
        serialised = json.dumps(d)
        assert "in_progress" in serialised
