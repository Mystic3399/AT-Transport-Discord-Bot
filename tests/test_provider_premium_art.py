"""Deterministic renderer regressions; no actual driver identity or totals."""
from decimal import Decimal
from unittest.mock import Mock, patch
from PIL import Image
import provider_premium_art as art


def test_identity_uses_only_authoritative_driver_number():
    with patch.object(art, 'fit', Mock()) as fit, patch.object(art, 'flag'):
        art._identity(None, None, '[999] Demo Driver', {'driver_number':17}, (0,0,200,40), (0,40,200,80))
        assert fit.call_args.args[2] == '017 | Demo Driver'
        fit.reset_mock()
        art._identity(None, None, '[999] Demo Driver', {}, (0,0,200,40), (0,40,200,80))
        assert fit.call_args.args[2] == 'Demo Driver'


def test_only_verified_status_draws_checkmark():
    draw=Mock()
    with patch.object(art, 'fit', Mock()) as fit:
        art._status(draw,(0,0,200,48),'Linked — verification pending')
        draw.line.assert_not_called()
        assert fit.call_args.args[2]=='LINKED / PENDING'
        art._status(draw,(0,0,200,48),'Verified')
        draw.line.assert_called_once()
        assert fit.call_args.args[2]=='VERIFIED'


def test_original_art_masks_every_dynamic_region():
    for source,boxes in art.MASKS.items():
        img=art._open(source)
        assert img.size==(1584,993)
        for x,y,r,b in boxes:
            # Every row of an inset is now a deterministic background
            # gradient, so no original illustrative text remains in it.
            for yy in (y, y+(b-y)//2,b):
                assert img.getpixel((x,yy))==img.getpixel((r,yy))


def test_pending_trucky_and_haulmp_never_render_supplied_unverified_amount():
    record={'status':'Selected — review pending','mileage':{'real':987654321,'race':987654321,'jobs':987654321},'haulmp_miles_driven':987654321}
    with patch.object(art,'fit', wraps=art.fit) as fit:
        for source in ('trucky','haulmp'):
            with Image.open(art.render_source('Demo Driver',source,record)) as img:
                assert img.size==(1584,993)
        strings=[str(call.args[2]) for call in fit.call_args_list]
        assert '987,654,321' not in strings
        assert 'UNAVAILABLE' in strings
        assert 'A&T MEMBER CONFIRMED' in strings
        assert 'TRACKING NOT CONNECTED' in strings


def test_all_provider_cards_render_at_expected_dimensions():
    record={'driver_number':17,'country_code':'GB','role':'DEMO ONLY',
            'status':'Verified','mileage':{'real':Decimal('12345678'),'race':Decimal('23456789'),'jobs':10000}}
    for source in ('trucksbook','trucky','haulmp'):
        with Image.open(art.render_source('[999] Very long demonstration display name',source,record)) as img:
            assert img.size==(1584,993)
    master={'real':Decimal(39999),'race':Decimal('59999.99'),'connections':{},
            'driver_number':17,'country_code':'GB','role':'DEMO ONLY'}
    with Image.open(art.render_master('Demo Driver',master)) as img:
        assert img.size==(1584,993)

def test_haulmp_roster_found_has_no_verified_tick_and_combined_has_separate_tracking_status():
    draw=Mock()
    with patch.object(art,'fit',Mock()) as fit:
        art._status(draw,(0,0,200,48),'Selected — review pending')
        draw.line.assert_not_called()
        assert fit.call_args.args[2]=='MEMBER CONFIRMED'
    master={'real':Decimal(39999),'race':Decimal('59999.99'),
            'connections':{'HaulMP':'Selected — review pending'},'role':'DEMO ONLY'}
    with patch.object(art,'fit',wraps=art.fit) as fit:
        with Image.open(art.render_master('Demo Driver',master)) as img:
            assert img.size==(1584,993)
        strings=[str(call.args[2]) for call in fit.call_args_list]
        assert 'MEMBER CONFIRMED' in strings and 'NOT CONNECTED' in strings
        assert 'VERIFIED' not in strings
