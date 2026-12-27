import copy
from decimal import Decimal
import pytest
import haulmp_public_roster as h
from unified_distance_units import KM_TO_MILES

def fixture():
    return {'company':{'id':'company-demo','slug':'ATransportLtd'},'roster':[
      {'driver':{'id':'driver-1','displayName':'SAME NAME','country':'ignored'},
       'joinedAt':'2026-12-01T12:00:00Z','role':'driver','kmTotal':1500,'km30':500,'deliveriesTotal':5,'deliveries30':2},
      {'driver':{'id':'driver-2','displayName':'SAME NAME'},
       'joinedAt':'2026-12-02T12:00:00Z','role':'driver','kmTotal':0,'km30':0,'deliveriesTotal':0,'deliveries30':0}],
      'recent':[{'id':'job-1','driver':{'id':'driver-1','displayName':'SAME NAME'},'origin':'A','destination':'B','cargo':'cargo',
                 'km':100,'status':'example-provider-status','at':'2026-12-03T12:00:00Z'}]}

def test_no_identity_match_by_display_name_and_no_false_zero():
    result=h.parse_public_company(fixture(),expected_company_id='company-demo')
    assert h.source_metrics_for_verified_id(result,independently_verified_haulmp_id=None) is None
    assert h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='SAME NAME') is None
    assert h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='driver-removed') is None
    partial=h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='driver-1')
    assert partial['reported_roster_miles']==Decimal(1500)*KM_TO_MILES
    assert partial['reported_roster_miles_30_days']==Decimal(500)*KM_TO_MILES
    assert not partial['history_is_complete'] and len(partial['recent_post_join_company_page_records'])==1
    assert partial['recent_post_join_company_page_records'][0]['status']=='example-provider-status'
    assert all(x not in partial for x in ('real','race','rank','eligible','displayName','country'))
    zero=h.source_metrics_for_verified_id(result,independently_verified_haulmp_id='driver-2')
    assert zero['reported_roster_miles']==Decimal(0)

@pytest.mark.parametrize('value',[True,-1,100.1,'100',None])
def test_reject_bad_distance(value):
    p=fixture();p['roster'][0]['kmTotal']=value
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')

def test_company_pin_and_duplicates():
    p=fixture()
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='unknown')
    p['company']['slug']='another-company'
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')
    p=fixture();p['roster'].append(copy.deepcopy(p['roster'][0]))
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')
    p=fixture();p['recent'].append(copy.deepcopy(p['recent'][0]))
    assert len(h.parse_public_company(p,expected_company_id='company-demo').recent)==1
    p['recent'][1]['km']=101
    with pytest.raises(ValueError):h.parse_public_company(p,expected_company_id='company-demo')

def test_haulmp_only_verified_member_does_not_claim_prejoin_or_lifetime_as_at_mileage():
    p=fixture()
    p['roster'][0]['kmTotal']=10000
    p['recent'][0]['status']='delivered'
    prejoin=copy.deepcopy(p['recent'][0]);prejoin.update(id='prejoin',at='2026-11-30T12:00:00Z',km=8000)
    independent=copy.deepcopy(p['recent'][0]);independent['id']='other-driver';independent['driver']['id']='driver-2'
    p['recent'] += [prejoin,independent]
    snapshot=h.parse_public_company(p,expected_company_id='company-demo')
    result=h.source_metrics_for_verified_id(snapshot,independently_verified_haulmp_id='driver-1')
    assert result['reported_roster_miles']==10000*KM_TO_MILES
    assert result['at_company_miles_driven'] is None
    assert 'company-only vs lifetime not confirmed' in result['scope']
    assert [j['id'] for j in result['recent_post_join_company_page_records']]==['job-1']
    assert not any(key in result for key in ('real','race','eligible','rank','permanent_achievements'))
    assert h.source_metrics_for_verified_id(snapshot,independently_verified_haulmp_id=None) is None
