"""What passes between the grid in the browser and the plate held in Python.

Every test here names a way the editor once put a wrong concentration in a well
without saying so. The JS hooks are run in node when there is one.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

pytest.importorskip("dash")

from plate_map_editor import app, example_state, new_state  # noqa: E402
from plate_map_editor.model import cell_matches  # noqa: E402

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _node(script: str):
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# ---- typing over a formula ------------------------------------------------- #
def _open_editor(source, shown):
    """What the cell editor holds after our hook, given what it opened with."""
    return _node(f"""
        let value = {json.dumps(shown)};
        const editor = {{getValue: () => value, setValue: v => {{ value = v; }}}};
        const hot = {{getActiveEditor: () => editor,
                      getSourceDataAtCell: () => {json.dumps(source)}}};
        ({app.begin_edit_js("conc")}).call(hot, 0, 2);
        console.log(JSON.stringify(value));
    """)


@needs_node
def test_typing_over_a_formula_replaces_it():
    """`50` typed over `=A2/2` used to become `=A2/250`: 0.2 instead of 50."""
    assert _open_editor("=B1/2", "") == ""


@needs_node
def test_reopening_a_formula_shows_plate_wells():
    assert _open_editor("=B1/2", "=B1/2") == "=A2/2"


# ---- after the server replaces the data ------------------------------------ #
def _replace_data(view):
    """Run the hook against a grid whose numbers arrive only after it returns."""
    return _node(f"""
        const sent = []; let cleared = 0; let computed = false;
        globalThis.window = {{dash_clientside: {{
            set_props: (id, props) => sent.push([id, props.data])}}}};
        const hot = {{clearUndo: () => {{ cleared += 1; }},
                      getData: () => computed ? [[40, 20]] : [[40, "=A1/2"]],
                      getSourceData: () => [[40, "=A1/2"]]}};
        ({app.after_update_data_js(view)}).call(hot);
        computed = true;
        setTimeout(() => console.log(JSON.stringify({{sent, cleared}})), 20);
    """)


@needs_node
def test_a_fill_sends_back_the_recalculated_numbers():
    """Filling H1 left H2 (`=H1/2`) at its old value in the saved workbook."""
    result = _replace_data("conc")
    [(store, data)] = result["sent"]
    assert store == "store-grid"
    assert data["rows"] == [[40, 20]]              # the numbers, not the formula
    assert data["source"] == [[40, "=A1/2"]]
    assert data["view"] == "conc" and data["recalc"] is True


@needs_node
@pytest.mark.parametrize("view", ["conc", "comp", "treatment"])
def test_replacing_the_data_drops_the_undo_stack(view):
    """Undoing across a Fill turned every formula on the plate into raw text."""
    result = _replace_data(view)
    assert result["cleared"] == 1
    if view != "conc":
        assert result["sent"] == []                # only numbers are recalculated


def test_the_hook_is_wired_to_the_grid():
    def find(node):
        if getattr(node, "id", None) == "hot":
            return node
        kids = getattr(node, "children", None)
        for kid in kids if isinstance(kids, (list, tuple)) else [kids]:
            hit = find(kid) if hasattr(kid, "to_plotly_json") else None
            if hit is not None:
                return hit
        return None

    assert find(app.layout()).afterUpdateData == app.after_update_data_js("conc")


# ---- clearing a formula well ----------------------------------------------- #
def test_a_formula_does_not_match_an_empty_well():
    """`Clear wells` left the old number on show: the leftover formula has no
    numeric value, so it looked the same as blank and was never overwritten."""
    assert not cell_matches("=K7/2", None, "conc")
    assert not cell_matches("=K7/2", 6.25, "conc")
    # and an ordinary edit still must not push data back, or undo is lost
    assert cell_matches("=K7/2", "=K7/2", "conc")
    assert cell_matches(None, None, "conc")
    assert cell_matches("", None, "conc")
    assert cell_matches(6.25, 6.25, "conc")


# ---- the component form ----------------------------------------------------- #
@pytest.mark.parametrize("active", [
    None,                                                            # New
    {"group": "Antibiotic", "name": None, "new_map": True},          # Open
])
def test_another_map_starts_with_a_blank_form(active):
    """Add used to carry the previous map's stock concentration over."""
    *fields, disabled, _style = app.fill_form(active, new_state(96))
    assert fields == [""] * 5
    assert disabled is True


def test_picking_a_group_keeps_what_was_typed():
    import dash

    *fields, disabled, _style = app.fill_form(
        {"group": "Antibiotic", "name": None}, example_state())
    assert fields == [dash.no_update] * 5
    assert disabled is True
