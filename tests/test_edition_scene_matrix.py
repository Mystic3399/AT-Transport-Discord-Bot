"""Every supported rig has four genuine full-scene assets, not a photo overlay."""
from PIL import Image
from hashlib import sha256
from unittest.mock import patch
from pathlib import Path
import tachograph
import trailer_catalog as tc
import provider_cards as pc
import legacy_cards as art


def test_every_compatible_rig_has_four_distinct_physical_scene_assets():
    matrix=tc.matrix(tachograph.available_trucks())
    paths=set()
    hashes=set()
    for truck,choices in matrix.items():
        for trailer in choices:
            base=tc.scene_path(truck,trailer)
            for edition in tc.EDITIONS:
                path=tc.edition_scene_path(truck,trailer,edition)
                assert path==tc.ART/'edition-scenes'/edition/base.name
                assert path.is_file()
                with Image.open(path) as img:
                    assert img.mode=='RGB'
                    assert img.width>=700 and img.height>=450
                    assert 1.45<=img.width/img.height<=1.55
                    img.verify()
                hashes.add(sha256(path.read_bytes()).hexdigest())
                paths.add(path)
    assert len(paths)==len(hashes)==4*sum(map(len,matrix.values()))==240
    assert set((tc.ART/'edition-scenes').glob('*/*.webp'))==paths


def test_actual_profile_renderer_selects_edition_specific_scene_not_original_photo():
    data={'truck_key':'volvo-fh6','trailer_key':'curtain','status':'Verified','name':'Demo','mileage':{'real':1234,'race':20,'jobs':2}}
    master=pc.master_record({'real_miles':1234,'trucky_race_miles':20},{},'A&T DRIVER')
    master.update(truck_key=data['truck_key'],trailer_key=data['trailer_key'])
    with patch.object(art.Image,'open',wraps=art.Image.open) as opened:
        pc.render_combined('Demo',master)
        for edition in ('trucksbook','trucky','haulmp'):
            pc.render('Demo',edition,data)
        paths={str(call.args[0]) for call in opened.call_args_list}
        for edition in tc.EDITIONS:
            assert any(p.endswith(f'edition-scenes/{edition}/volvo-fh6--curtain.webp') for p in paths)
        assert not any(p.endswith('trailer-scenes/volvo-fh6--curtain.webp') for p in paths)


def test_unknown_preference_falls_back_to_exact_same_rig_only():
    assert tc.edition_scene_path('volvo-fh6','unsupported','combined').name=='volvo-fh6.webp'
    import pytest
    with pytest.raises(ValueError):
        tc.edition_scene_path('volvo-fh6','curtain','../../evil')
    with pytest.raises(ValueError):
        tc.edition_scene_path('../evil','curtain','combined')


def test_connection_label_is_uniform_but_does_not_change_verification():
    for status in ('Verified','Connected','A&T tracking linked','Linked — verification pending'):
        assert art.connection_badge(status,'Demo')[0]=='CONNECTED'
    assert art.connection_badge('Selected — review pending','Demo')[0]=='CONNECTED'
    assert art.connection_badge('Selected — review pending',None)[0]=='PENDING'
    assert art.connection_badge('Pending verification','Demo')[0]=='PENDING'
    assert art.connection_badge('Not linked','Demo')[0]=='NOT CONNECTED'
    assert art.connection_badge('Status unavailable','Demo')[0]=='UNAVAILABLE'
    assert art._source_data({'status':'Linked — verification pending','mileage':{'real':1000}}) is None
    assert art._source_data({'status':'Selected — review pending','mileage':{'real':1000}}) is None


def test_ornate_layout_assets_are_unique_and_readable():
    expected={f'{edition}-{part}.webp' for edition in tc.EDITIONS for part in ('rail','plaque')}
    files=list((tc.ART/'edition-ui').glob('*.webp'))
    assert {p.name for p in files}==expected
    assert len({sha256(p.read_bytes()).hexdigest() for p in files})==8
    for p in files:
        with Image.open(p) as im:
            assert im.mode=='RGB' and min(im.size)>=270
            im.verify()


def test_complete_rigs_render_with_default_alt_recovery_heavy_and_ats():
    # Exercise the real Discord front render entrypoint for an ordinary
    # tractor / alternate, 8x4 oversize haul, recovery, and ATS combo.
    for i,(edition,truck,trailer) in enumerate([
        ('combined','scania-s-r-next-gen','auto'),
        ('trucksbook','volvo-fh16-heavy-haul','low-loader-blade'),
        ('trucky','scania-s-wrecker','auto'),
        ('haulmp','kenworth-w900-highway-killer','tanker'),
        ('combined','mercedes-actros-8x4-heavy-haul','low-loader-transformer'),
        ('trucky','peterbilt-389','flatbed'),
    ]):
        record={'truck_key':truck,'trailer_key':trailer,'country_code':'GB','driver_number':17,
                'status':'Verified','name':'DemoDriver','mileage':{'real':1500,'race':40,'jobs':2}}
        if edition=='combined':
            master=pc.master_record({'real_miles':1500,'trucky_race_miles':40},{'Steam':'Verified'},'A&T DRIVER')
            master.update(record)
            # Combined record must keep canonical totals; demo source data
            # never replaces them.
            card=pc.render_combined('Example',master)
        else:card=pc.render('Example',edition,record)
        with Image.open(card) as im:
            assert im.size==(1584,1113)
            im.verify()
