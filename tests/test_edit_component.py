"""Editing a component: the form follows the selection, and wells follow the edit."""

from __future__ import annotations

import pytest

from plate_map_editor import edit_component, find_component, new_state, to_long
from plate_map_editor.model import groups, sync_layers


@pytest.fixture
def plate():
    """Kan in three wells of `Drug`; VHL occupying one of them in `Bait`."""
    state = new_state(96)
    state["components"] = [
        {"group": "Drug", "name": "Kan", "unit": "ug/mL",
         "stock": 50.0, "stock_unit": "mg/mL", "hue": 0},
        {"group": "Bait", "name": "VHL", "unit": "uM",
         "stock": 10.0, "stock_unit": "uM", "hue": 1},
    ]
    sync_layers(state)
    drug, bait = state["layers"]["Drug"], state["layers"]["Bait"]
    for col in range(3):
        drug["comp"][0][col] = "Kan"
        drug["conc"][0][col] = 10.0 * (col + 1)
    drug["formula"][0][2] = "=A2*1.5"
    bait["comp"][0][2] = "VHL"
    bait["conc"][0][2] = 0.5
    return state


def _named(state, group, name):
    layer = state["layers"].get(group, {"comp": []})
    return sum(1 for row in layer["comp"] for cell in row if cell == name)


# --------------------------------------------------------------------------- #
# the model
# --------------------------------------------------------------------------- #
def test_metadata_only_edit(plate):
    blocked = edit_component(plate, "Drug", "Kan", to_group="Drug", to_name="Kan",
                             unit="mg/L", stock=99, stock_unit="g/L")
    comp = find_component(plate, "Drug", "Kan")
    assert blocked == 0
    assert (comp["unit"], comp["stock"], comp["stock_unit"]) == ("mg/L", 99.0, "g/L")
    assert _named(plate, "Drug", "Kan") == 3          # wells untouched


def test_rename_carries_every_well(plate):
    blocked = edit_component(plate, "Drug", "Kan", to_group="Drug",
                             to_name="Kanamycin", unit="ug/mL",
                             stock=50, stock_unit="mg/mL")
    assert blocked == 0
    assert _named(plate, "Drug", "Kanamycin") == 3
    assert _named(plate, "Drug", "Kan") == 0
    assert find_component(plate, "Drug", "Kan") is None
    # values and formulas ride along with the name
    assert plate["layers"]["Drug"]["conc"][0][:3] == [10.0, 20.0, 30.0]
    assert plate["layers"]["Drug"]["formula"][0][2] == "=A2*1.5"


def test_rename_keeps_the_hue(plate):
    """A component that changes name is the same reagent; it keeps its colour."""
    before = find_component(plate, "Drug", "Kan")["hue"]
    edit_component(plate, "Drug", "Kan", to_group="Drug", to_name="Kanamycin")
    assert find_component(plate, "Drug", "Kanamycin")["hue"] == before


def test_moving_group_takes_the_wells_it_can(plate):
    blocked = edit_component(plate, "Drug", "Kan", to_group="Bait", to_name="Kan",
                             unit="ug/mL", stock=50, stock_unit="mg/mL")
    assert blocked == 1                               # the well VHL already held
    assert plate["layers"]["Bait"]["comp"][0][:3] == ["Kan", "Kan", "VHL"]
    assert plate["layers"]["Bait"]["conc"][0][:3] == [10.0, 20.0, 0.5]
    assert "Drug" not in plate["layers"]              # the group emptied out
    assert groups(plate) == ["Bait"]


def test_moving_group_does_not_leave_wells_behind(plate):
    edit_component(plate, "Drug", "Kan", to_group="Bait", to_name="Kan")
    assert _named(plate, "Drug", "Kan") == 0


def test_a_blocked_well_is_reported_not_silently_dropped(plate):
    """The count is the whole point: the well's value is gone and must be said."""
    blocked = edit_component(plate, "Drug", "Kan", to_group="Bait", to_name="Kan")
    assert blocked == 1
    assert not any(row["concentration"] == 30.0 for row in to_long(plate)
                   if row["component"] == "Kan")


def test_renaming_onto_an_existing_component_is_refused(plate):
    with pytest.raises(ValueError, match="already exists"):
        edit_component(plate, "Drug", "Kan", to_group="Bait", to_name="VHL")
    assert find_component(plate, "Drug", "Kan") is not None      # nothing changed


@pytest.mark.parametrize("group,name", [("", "Kan"), ("Drug", ""), ("Drug", "   ")])
def test_a_component_needs_a_group_and_a_name(plate, group, name):
    with pytest.raises(ValueError, match="needs a group and a name"):
        edit_component(plate, "Drug", "Kan", to_group=group, to_name=name)


def test_editing_something_that_is_not_there(plate):
    with pytest.raises(KeyError):
        edit_component(plate, "Drug", "Nope", to_group="Drug", to_name="x")


def test_names_are_stripped(plate):
    edit_component(plate, "Drug", "Kan", to_group="  Drug  ", to_name="  Kan  ")
    assert find_component(plate, "Drug", "Kan") is not None


def test_an_edited_map_still_round_trips(plate, tmp_path):
    from plate_map_editor import read_xlsx, write_xlsx

    edit_component(plate, "Drug", "Kan", to_group="Bait", to_name="Kanamycin",
                   unit="mg/L", stock=7, stock_unit="g/L")
    write_xlsx(plate, tmp_path / "edited.xlsx")
    assert to_long(read_xlsx(tmp_path / "edited.xlsx")) == to_long(plate)


# --------------------------------------------------------------------------- #
# the form and the button
# --------------------------------------------------------------------------- #
def test_the_section_is_named_for_both_jobs():
    dash = pytest.importorskip("dash")  # noqa: F841
    from plate_map_editor import create_app

    def labels(node, found=None):
        found = found if found is not None else []
        if isinstance(node, str):
            found.append(node)
        kids = getattr(node, "children", None)
        if kids is not None:
            for kid in (kids if isinstance(kids, (list, tuple)) else [kids]):
                labels(kid, found)
        return found

    text = labels(create_app().layout())
    assert "Add / edit component" in text
    assert "Add component" not in text


def test_update_starts_disabled():
    pytest.importorskip("dash")
    from plate_map_editor import create_app

    def find(node):
        if getattr(node, "id", None) == "update-btn":
            return node
        kids = getattr(node, "children", None)
        if kids is not None:
            for kid in (kids if isinstance(kids, (list, tuple)) else [kids]):
                hit = find(kid)
                if hit is not None:
                    return hit
        return None

    button = find(create_app().layout())
    assert button is not None and button.disabled is True
    assert button.style["cursor"] == "not-allowed"


def test_only_one_callback_writes_each_form_field():
    """Two writers on a field would race whenever both are triggered at once."""
    pytest.importorskip("dash")
    from dash import _callback
    import plate_map_editor.app  # noqa: F401

    writers: dict = {}
    for key, spec in _callback.GLOBAL_CALLBACK_MAP.items():
        outs = spec["output"] if isinstance(spec["output"], list) else [spec["output"]]
        for out in outs:
            writers.setdefault((out.component_id, out.component_property), []).append(key)
    for field in ("f-group", "f-name", "f-unit", "f-stock", "f-stock-unit"):
        assert len(writers[(field, "value")]) == 1, f"{field} has rival writers"
