"""Deterministic renderer regressions; no actual driver identity or totals."""
from decimal import Decimal
from datetime import datetime, timezone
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


def test_only_separate_report_is_displayed_and_never_counted_or_verified():
    report={'miles':Decimal('123456789.99'),'status':'fresh',
            'checked_at':datetime(2026,12,27,13,20,tzinfo=timezone.utc)}
    record={'status':'Selected — review pending','haulmp_public_report':report,
            'haulmp_miles_driven':987654321,'role':'DEMO ONLY'}
    master={**record,'real':Decimal(39999),'race':Decimal(59999),
            'connections':{'HaulMP':'Selected — review pending'}}
    with patch.object(art,'fit',wraps=art.fit) as fit:
        with Image.open(art.render_source('Demo Driver','haulmp',record)) as img:
            assert img.size==(1584,993)
        strings=[str(call.args[2]) for call in fit.call_args_list]
        assert '123,456,789' in strings and 'PUBLIC REPORTED TOTAL' in strings
        assert '987,654,321' not in strings and 'VERIFIED' not in strings
        assert 'NOT CREDITED • OWNERSHIP UNVERIFIED • MILEAGE SCOPE UNKNOWN' in strings
        assert 'LAST CHECKED 27 Dec 2026 13:20 UTC' in strings
        fit.reset_mock()
        with Image.open(art.render_master('Demo Driver',master)) as img:
            assert img.size==(1584,993)
        strings=[str(call.args[2]) for call in fit.call_args_list]
        assert '39,999' in strings and '59,999' in strings and '123,456,789' in strings
        assert 'PUBLIC / NOT CREDITED' in strings and 'SCOPE UNKNOWN' in strings
        assert 'MEMBER CONFIRMED' in strings and 'VERIFIED' not in strings


def test_public_report_stale_and_zero_are_explicit_and_invalid_reports_ignored():
    assert art._public_haulmp({'haulmp_public_report':{'miles':Decimal(0),'status':'stale'}})==(Decimal(0),True,'CHECK TIME UNKNOWN')
    for miles in (None,Decimal('-1'),Decimal('NaN'),Decimal('Infinity'),True,0):
        assert art._public_haulmp({'haulmp_public_report':{'miles':miles,'status':'fresh'}}) is None
    assert art._public_haulmp({'haulmp_public_report':{'miles':Decimal(100),'status':'unavailable'}}) is None
    with patch.object(art,'fit',wraps=art.fit) as fit:
        record={'status':'Selected — review pending','haulmp_public_report':{'miles':Decimal(0),'status':'stale'}}
        art.render_source('Demo Driver','haulmp',record)
        strings=[str(call.args[2]) for call in fit.call_args_list]
        assert '0' in strings and 'PUBLIC REPORTED TOTAL • STALE' in strings

def test_public_report_enabled_but_unavailable_is_explicit_never_invents_miles():
    record={'status':'Selected — review pending','haulmp_public_reporting_active':True,
            'haulmp_public_report':{'status':'unavailable','miles':None,'checked_at':None},'haulmp_miles_driven':123456789}
    with patch.object(art,'fit', wraps=art.fit) as fit:
        with Image.open(art.render_source('Demo Driver','haulmp',record)) as img:
            assert img.size==(1584,993)
        text=[str(call.args[2]) for call in fit.call_args_list]
        assert 'PUBLIC REPORT UNAVAILABLE' in text and 'UNAVAILABLE' in text
        assert 'VERIFIED MILEAGE CREDIT PENDING SECURE LINK' in text
        assert '123,456,789' not in text
    master={'real':Decimal(39999),'race':Decimal('59999.99'),
            'connections':{'HaulMP':'Selected — review pending'},'haulmp_public_reporting_active':True}
    with patch.object(art,'fit', wraps=art.fit) as fit:
        with Image.open(art.render_master('Demo Driver',master)) as img:
            assert img.size==(1584,993)
        text=[str(call.args[2]) for call in fit.call_args_list]
        assert 'PUBLIC REPORT' in text and 'UNAVAILABLE' in text and 'MEMBER CONFIRMED' in text
