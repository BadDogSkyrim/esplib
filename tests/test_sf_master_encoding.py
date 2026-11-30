"""Starfield numbers a plugin's masters by kind, not by position.

Measured on CK-written plugins (Bad Dog's Data, 2026-11-26):

    full master          its number among the FULL masters             (every file)
    small (0x100)        FE + 12-bit small-master number + 12-bit obj   GSN-World -> GSN FE000838
    medium (0x400)       FD + 8-bit medium-master number + 16-bit obj   CM-NPC Morphs overrides an
                                                                        SFBGS003 NPC as FD000E99

The plugin's own records are numbered as the next master of the plugin's own kind (2026-11-30):

    full plugin          the count of full masters                      SeamlessCityInteriors 01
    small plugin         FE + the count of small masters + 12-bit obj   SFBGS004 FE000xxx,
                                                                        SFBGS047 FE001xxx
    medium plugin        FD + the count of medium masters + 16-bit obj

That is how Bethesda writes them, and xEdit calls anything else a HITME ("internal file FormID is
a HITME: 020008A8 (should be FE0008A8)"). Some mod light plugins (GSN.esm, CM-MegaMod.esm) write
the count of full masters instead, and the game takes them, so that form still reads as the
plugin's own; esplib just doesn't write it.

Fallout 4 and Skyrim number masters by position, ESL masters included (test_esl_override_formid).
esplib used the positional scheme for Starfield too, so once a plugin had a small or medium master
every index after it was shifted: the furrifier's FSFNPC.esm pointed its NPCs' hair (in the small
FSFHair.esm) at SFBGS00D's NAVM 0x8B4, and xEdit showed it so.

The TES4 flags differ too: Starfield's small flag is 0x100 and medium 0x400 (xEdit sf1 TES4);
0x200, the ESL flag of Skyrim and Fallout 4, is Starfield's "Update".
"""
import os
import struct

import pytest

from esplib import LoadOrder, Plugin, PluginSet
from esplib.record import Record, SubRecord
from esplib.utils import FormID

SF = 0.96
FLAG_SMALL, FLAG_UPDATE, FLAG_MEDIUM = 0x100, 0x200, 0x400


def raw_flags(path):
    with open(path, 'rb') as f:
        return struct.unpack('<I', f.read(12)[8:12])[0]


def raw_records(path):
    """{EditorID: (header FormID, [4-byte subrecord values])}, read from the bytes, not esplib."""
    data = open(path, 'rb').read()
    out = {}

    def walk(p, end):
        while p + 24 <= end:
            sig, size = data[p:p + 4], struct.unpack_from('<I', data, p + 4)[0]
            if sig == b'GRUP':
                walk(p + 24, p + size)
                p += size
                continue
            fid = struct.unpack_from('<I', data, p + 12)[0]
            body, q, edid, vals = data[p + 24:p + 24 + size], 0, None, []
            while q + 6 <= len(body):
                s, n = body[q:q + 4], struct.unpack_from('<H', body, q + 4)[0]
                d = body[q + 6:q + 6 + n]
                if s == b'EDID':
                    edid = d.rstrip(b'\0').decode()
                elif n == 4:
                    vals.append(struct.unpack('<I', d)[0])
                q += 6 + n
            out[edid] = (fid, vals)
            p += 24 + size
    walk(24 + struct.unpack_from('<I', data, 4)[0], len(data))
    return out


def sf_plugin(path, masters=(), small=False, medium=False):
    p = Plugin()
    p.file_path = path
    p.header.version = SF
    p.header.is_esm = True
    p.header.is_esl = small
    p.header.is_medium = medium
    p.header.masters = list(masters)
    p.header.master_sizes = [0] * len(masters)
    return p


def keyword(plugin, edid):
    rec = Record('KYWD', FormID(0))
    rec.add_subrecord('EDID', edid)
    plugin.add_record(rec)
    return rec


# Masters in load order: Base (full), Tiny (small), Mid (medium), Other (full).
MASTERS = [('Base.esm', {}), ('Tiny.esm', {'small': True}), ('Mid.esm', {'medium': True}),
           ('Other.esm', {})]


@pytest.fixture
def world(tmp_path):
    for name, kind in MASTERS:
        m = sf_plugin(tmp_path / name, ['Base.esm'] if name != 'Base.esm' else [], **kind)
        keyword(m, f'{name[:-4]}_K')
        m.save()
    return tmp_path


def load_order(tmp_path, names):
    ps = PluginSet(LoadOrder.from_list(list(names), data_dir=str(tmp_path), game_id='sf1'))
    for n in names:
        ps.load_plugin(n)
    return ps


def build_patch(tmp_path, small=True, medium=False):
    """A patch mastering all four, with a list referencing a record in each and one of its own,
    and an override of Mid's keyword. Returns its path."""
    names = [n for n, _ in MASTERS]
    ps = load_order(tmp_path, names)
    patch = sf_plugin(tmp_path / 'Patch.esm', names, small=small, medium=medium)
    patch.plugin_set = ps
    lst = Record('FLST', FormID(0))
    lst.add_subrecord('EDID', 'Patch_List')
    patch.add_record(lst)
    mine = keyword(patch, 'Patch_Own')
    for name in names:
        m = ps.get_plugin(name)
        rec = m.get_record_by_editor_id(f'{name[:-4]}_K')
        sr = lst.add_subrecord('LNAM', b'\0' * 4)
        patch.write_form_id(sr, 0, m.normalize_form_id(rec.form_id))
    sr = lst.add_subrecord('LNAM', b'\0' * 4)
    patch.write_form_id(sr, 0, mine.form_id)
    mid = ps.get_plugin('Mid.esm')
    patch.copy_record(mid.get_record_by_editor_id('Mid_K'), mid)
    patch.save()
    return patch.file_path


def test_flags_small_and_medium_are_starfields_bits(tmp_path):
    for name, kind, want in (('S.esm', {'small': True}, FLAG_SMALL), ('M.esm', {'medium': True}, FLAG_MEDIUM),
                             ('F.esm', {}, 0)):
        p = sf_plugin(tmp_path / name, ['Base.esm'], **kind)
        p.save()
        flags = raw_flags(p.file_path)
        assert flags & (FLAG_SMALL | FLAG_UPDATE | FLAG_MEDIUM) == want, (name, hex(flags))
        again = Plugin(p.file_path)
        assert (again.header.is_esl, again.header.is_medium) == (bool(kind.get('small')), bool(kind.get('medium')))


def test_update_flag_is_kept_and_not_taken_for_light(tmp_path):
    p = sf_plugin(tmp_path / 'U.esm', ['Base.esm'])
    p.save()
    data = bytearray(open(p.file_path, 'rb').read())
    struct.pack_into('<I', data, 8, raw_flags(p.file_path) | FLAG_UPDATE)
    open(p.file_path, 'wb').write(data)
    again = Plugin(p.file_path)
    assert not again.header.is_esl, "Starfield's 0x200 is Update, not light"
    again.save()
    assert raw_flags(p.file_path) & FLAG_UPDATE, 'a rewrite keeps the Update bit'


def test_references_are_written_the_starfield_way(world):
    raw = raw_records(build_patch(world))
    obj = {n: raw_records(world / n)[f'{n[:-4]}_K'][0] & 0xFFF for n, _ in MASTERS}
    own_fid = raw['Patch_Own'][0]
    assert own_fid >> 12 == 0xFE001, f'a small plugin: FE + the count of small masters (Tiny): {own_fid:08X}'
    assert raw['Patch_List'][1] == [
        0x00000000 | obj['Base.esm'],                    # Base: full master 0
        0xFE000000 | obj['Tiny.esm'],                    # Tiny: small master 0
        0xFD000000 | obj['Mid.esm'],                     # Mid: medium master 0
        0x01000000 | obj['Other.esm'],                   # Other: full master 1
        own_fid,
    ], [f'{v:08X}' for v in raw['Patch_List'][1]]
    assert raw['Mid_K'][0] == 0xFD000000 | obj['Mid.esm'], 'an override of a medium master is FD'


def test_a_full_patch_numbers_its_own_records_after_its_full_masters(world):
    raw = raw_records(build_patch(world, small=False))
    assert raw['Patch_Own'][0] >> 24 == 2, 'the count of full masters (Base, Other)'


def test_a_medium_patch_numbers_its_own_records_after_its_medium_masters(world):
    raw = raw_records(build_patch(world, small=False, medium=True))
    own_fid = raw['Patch_Own'][0]
    assert own_fid >> 16 == 0xFD01, f'FD + the count of medium masters (Mid): {own_fid:08X}'
    assert raw['Patch_List'][1][-1] == own_fid, 'and a reference to it reads the same'


def test_a_small_plugins_own_records_must_fit_12_bits(world):
    ps = load_order(world, [n for n, _ in MASTERS])
    patch = sf_plugin(world / 'Small.esm', ['Base.esm'], small=True)
    patch.plugin_set = ps
    assert patch.encode_form_id(None, 0xFFF) == 0xFE000FFF
    from esplib.exceptions import PluginError
    with pytest.raises(PluginError):
        patch.encode_form_id(None, 0x1000)


def test_own_records_in_the_full_count_form_still_read_as_own(world):
    """Mod light plugins (GSN.esm, CM-MegaMod.esm) and FSFTools before 2026-11-30 number a small
    plugin's own records with the count of full masters. They're still the plugin's own."""
    ps = load_order(world, [n for n, _ in MASTERS])
    patch = sf_plugin(world / 'Old.esm', [n for n, _ in MASTERS], small=True)
    patch.plugin_set = ps
    assert patch.decode_form_id(0x02000801) == (None, 0x801)
    assert patch.decode_form_id(0xFE001801) == (None, 0x801)
    assert patch.encode_form_id(None, 0x801) == 0xFE001801, 'written the Bethesda way'


def test_references_read_back_to_the_right_records(world):
    path = build_patch(world)
    ps = load_order(world, [n for n, _ in MASTERS] + ['Patch.esm'])
    patch = ps.get_plugin('Patch.esm')
    lst = patch.get_record_by_editor_id('Patch_List')
    got = []
    for sr in lst.get_subrecords('LNAM'):
        chain = ps.get_override_chain(patch.normalize_form_id(sr.get_form_id()))
        got.append((chain[0].plugin.file_path.name, chain[0].editor_id))   # where it's defined
    assert got == [('Base.esm', 'Base_K'), ('Tiny.esm', 'Tiny_K'), ('Mid.esm', 'Mid_K'),
                   ('Other.esm', 'Other_K'), ('Patch.esm', 'Patch_Own')], got
    override = patch.get_record_by_editor_id('Mid_K')
    chain = ps.get_override_chain(patch.normalize_form_id(override.form_id))
    assert [r.plugin.file_path.name for r in chain] == ['Mid.esm', 'Patch.esm'], 'it overrides Mid_K'
    assert path.exists()


def test_a_loaded_plugin_saves_byte_for_byte(world):
    path = build_patch(world)
    before = open(path, 'rb').read()
    ps = load_order(world, [n for n, _ in MASTERS] + ['Patch.esm'])
    ps.get_plugin('Patch.esm').save(world / 'Again.esm')
    assert open(world / 'Again.esm', 'rb').read() == before


def test_a_master_spelled_in_another_case_is_found(world):
    """Master lists spell names in any case (SFBGS050 masters 'sfbgs00d.esm'): the loaded plugin's
    kind is still found."""
    ps = load_order(world, [n for n, _ in MASTERS])
    patch = sf_plugin(world / 'Lower.esm', ['base.esm', 'tiny.esm'])
    patch.plugin_set = ps
    assert patch.master_kind('tiny.esm') == 'small'
    assert patch.encode_form_id(1, 0x801) == 0xFE000801


def test_an_unknown_master_kind_is_refused(tmp_path):
    """Without the master's header, a Starfield reference can't be encoded: say so, don't guess."""
    patch = sf_plugin(tmp_path / 'Patch.esm', ['Nowhere.esm'])
    keyword(patch, 'Patch_Own')
    with pytest.raises(Exception) as e:
        patch.save()
    assert 'Nowhere.esm' in str(e.value)


# -- real plugins written by the Creation Kit --

def _data():
    from esplib.game_discovery import find_game_data
    try:
        found = find_game_data('sf1')
    except Exception:
        found = None
    return found


def _real(monkeypatch, names, parse):
    """A load order of `names`. Only the plugins in `parse` are read past the header, and only
    those groups: the masters just have to be there for their flags. String tables are skipped
    (Starfield.esm's are in a BA2 the reader can't open yet)."""
    data = _data()
    if data is None or not all(os.path.isfile(os.path.join(str(data), n)) for n in names):
        pytest.skip(f'needs Starfield with {names}')
    monkeypatch.setattr(Plugin, '_load_string_tables', lambda self: None)
    ps = PluginSet(LoadOrder.from_list(list(names), data_dir=str(data), game_id='sf1'))
    for n in names:
        assert ps.load_plugin(n, only_signatures=parse.get(n, set())) is not None, n
    return ps


def test_ck_small_master_reference_reads_into_the_small_master(monkeypatch):
    """GSN-World.esm (masters Starfield, GSN small, SFBGS008 small, SFBGS003 medium) refers to
    GSN.esm's records as FE000xxx."""
    names = ['Starfield.esm', 'GSN.esm', 'SFBGS008.esm', 'SFBGS003.esm', 'GSN-World.esm']
    every = None                                    # all groups
    ps = _real(monkeypatch, names, {'GSN.esm': every, 'GSN-World.esm': every})
    world = ps.get_plugin('GSN-World.esm')
    hits = 0
    for rec in world.records:
        for sr in rec.subrecords:
            if len(sr.data) == 4 and struct.unpack('<I', sr.data)[0] >> 24 == 0xFE:
                target = ps.resolve_form_id(sr.get_form_id(), world)
                assert target is not None and target.plugin.file_path.name == 'GSN.esm', \
                    (rec.editor_id, sr.signature, sr.data.hex())
                hits += 1
    assert hits > 0


def test_ck_medium_override_overrides_the_medium_master(monkeypatch):
    """CM-NPC Morphs.esm (masters Starfield, SFBGS003 medium) overrides an SFBGS003 NPC as
    FD000E99."""
    names = ['Starfield.esm', 'SFBGS003.esm', 'CM-NPC Morphs.esm']
    ps = _real(monkeypatch, names, {'SFBGS003.esm': {'NPC_'}, 'CM-NPC Morphs.esm': {'NPC_'}})
    morphs = ps.get_plugin('CM-NPC Morphs.esm')
    rec = next(r for r in morphs.records if int(r.form_id.value) >> 24 == 0xFD)
    chain = ps.get_override_chain(morphs.normalize_form_id(rec.form_id))
    assert chain is not None and chain[0].plugin.file_path.name == 'SFBGS003.esm', rec.editor_id


@pytest.mark.parametrize('names, small_masters', [
    (['Starfield.esm', 'SFBGS004.esm'], 0),
    (['Starfield.esm', 'SFBGS004.esm', 'SFBGS00D.esm', 'SFBGS047.esm'], 1),
])
def test_bethesda_small_plugins_own_records_encode_as_written(monkeypatch, names, small_masters):
    """Bethesda's small plugins write their own records as FE + the count of their small masters
    (SFBGS004 FE000xxx; SFBGS047, after one small master, FE001xxx). esplib writes them the same."""
    me = names[-1]
    ps = _real(monkeypatch, names, {me: None})
    p = ps.get_plugin(me)
    assert {m.lower() for m in p.header.masters} <= {n.lower() for n in names[:-1]}, p.header.masters
    own = 0
    for rec in p.records:
        raw = int(rec.form_id.value)
        master, obj = p.decode_form_id(raw)
        if master is None:
            assert raw >> 12 == 0xFE000 | small_masters, f'{rec.editor_id} {raw:08X}'
            assert p.encode_form_id(None, obj) == raw, f'{rec.editor_id} {raw:08X}'
            own += 1
    assert own > 0
