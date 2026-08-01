"""A plugin referencing its own records must stay local.

denormalize_form_id used to fall through to its lazy-add branch for a
self-reference. add_master correctly refuses the self-add, but the
caller took `len(masters) - 1` regardless — the last *existing* master —
so the reference silently pointed at an unrelated plugin.

This only bites after a save: saving stamps local FormIDs from the
sentinel to a concrete self index, so the "is this local?" sentinel
check upstream stops matching and the value reaches this path.
"""

import pytest

from esplib import LoadOrder, Plugin, PluginSet
from esplib.utils import AbsoluteFormID


@pytest.fixture
def injected_patch(tmp_path):
    """A patch with several masters, injected into a PluginSet the way
    the furrifier injects its freshly-written patch."""
    lo = LoadOrder.from_list([], data_dir=str(tmp_path), game_id="tes5")
    ps = PluginSet(lo)

    masters = []
    for name in ("Alpha.esm", "Beta.esm", "Gamma.esm"):
        m = Plugin.new_plugin(tmp_path / name)
        m.plugin_set = ps
        ps.load_order.plugins.append(name)
        ps._plugins[name] = m
        ps._loaded_full[name] = True
        masters.append(name)

    patch = Plugin.new_plugin(tmp_path / "Patch.esp")
    patch.plugin_set = ps
    for name in masters:
        patch.add_master(name)
    ps.load_order.plugins.append("Patch.esp")
    ps._plugins["Patch.esp"] = patch
    ps._loaded_full["Patch.esp"] = True
    ps.invalidate()
    return ps, patch


def test_self_reference_returns_the_local_sentinel(injected_patch):
    ps, patch = injected_patch
    own = ps.absolute_form_id("Patch.esp", 0x000808)
    assert own is not None

    raw = patch.denormalize_form_id(own)

    assert (raw >> 24) == patch._LOCAL_SENTINEL, (
        f"self-reference denormalized to file index 0x{raw >> 24:02X}; "
        f"expected the local sentinel"
    )
    assert (raw & 0xFFFFFF) == 0x000808


def test_self_reference_does_not_alias_a_master(injected_patch):
    """The specific failure: it came back as the last existing master."""
    ps, patch = injected_patch
    before = list(patch.header.masters)

    raw = patch.denormalize_form_id(
        ps.absolute_form_id("Patch.esp", 0x000808))

    file_idx = raw >> 24
    assert file_idx != len(before) - 1, "aliased the last master"
    assert patch.header.masters == before, "must not gain a master"


def test_self_reference_is_registered_for_save_fixup(injected_patch):
    """write_form_id must queue the sentinel for save-time stamping,
    otherwise the sentinel would be written to disk verbatim."""
    ps, patch = injected_patch
    rec = patch.new_record("NPC_", edid="Someone")
    patch.add_record(rec)
    sr = rec.add_subrecord("RNAM", b"\x00\x00\x00\x00")

    patch.write_form_id(sr, 0, ps.absolute_form_id("Patch.esp", 0x000808))

    assert (sr.get_uint32() >> 24) == patch._LOCAL_SENTINEL
    assert any(entry[0] is sr for entry in patch._local_formid_fixups), \
        "self-reference was not queued for save-time fixup"


def test_real_master_reference_still_resolves(injected_patch):
    ps, patch = injected_patch
    raw = patch.denormalize_form_id(
        ps.absolute_form_id("Beta.esm", 0x001234))
    assert patch.header.masters[raw >> 24].lower() == "beta.esm"
    assert (raw & 0xFFFFFF) == 0x001234
