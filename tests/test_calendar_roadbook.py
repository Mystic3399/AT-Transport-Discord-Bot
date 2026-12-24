import unittest
from datetime import datetime,timezone
from calendar_roadbook import road_facts,roadbook_embed
UTC=timezone.utc
NOW=datetime(2026,12,24,8,0,tzinfo=UTC)
def event(i='CVY-1',**kw):
    return dict(id=i,title='Fixture convoy',game='ets2',server='Europe 1',origin='Calais',destination='Barcelona',meet_at='2027-01-06T19:00:00Z',depart_at='2027-01-06T20:00:00Z',**kw)
class RoadbookTests(unittest.TestCase):
    def test_extract_only_explicit_public_fields(self):
        notes='Private narrative must not appear.\n- **Distance:** 896 Miles\n### SERVER & DLC REQUIREMENTS\n- **Required DLC:** Going East! and Beyond the Baltic Sea'
        self.assertEqual(road_facts(notes),{'distance':'896 Miles','dlc':'Going East! and Beyond the Baltic Sea'})
        self.assertEqual(road_facts('🛣️ Distance: Approximately 791 miles\n🎮 Required DLCs:\n- Vive la France!\n- Iberia\n\nOther text'),{'distance':'Approximately 791 miles','dlc':'Vive la France! + Iberia'})
        self.assertEqual(road_facts('🌍 **DLC REQUIRED**\n\nNordic Horizons – Scandinavia Expansion\n\nWhy join us'),{'dlc':'Nordic Horizons – Scandinavia Expansion'})
        self.assertEqual(road_facts('A trip of 200 miles. DLC may be needed.'),{})
    def test_event_details_and_safe_links(self):
        row=event(notes='• Published health narrative must not appear.\n• Total Distance: 1,288 km (approx 56 mins)\n• DLC Required: None')
        payload=roadbook_embed([row],NOW)
        s=payload['fields'][0]['value']
        for text in ('Calais → Barcelona','19:00 GMT','20:00 GMT','ETS2','Europe 1','1,288 km','None','/convoys/CVY-1'):self.assertIn(text,s)
        self.assertNotIn('health narrative',s)
        payload=roadbook_embed([event('invalid/../../path')],NOW)
        self.assertNotIn('invalid/',str(payload))
    def test_past_and_unpublished_calendar_events_ignored_bst_correct(self):
        rows=[event()|{'depart_at':'2026-12-23T19:00:00Z'}]
        other=[{'title':'August anniversary','starts_at':'2027-08-24T20:00:00Z','ends_at':'2027-08-24T21:00:00Z'},
               {'title':'Cancelled fixture','starts_at':'2027-08-25T20:00:00Z','status':'cancelled'},
               {'title':'Private fixture','starts_at':'2027-08-26T20:00:00Z','visibility':'private'}]
        payload=roadbook_embed(rows,NOW,other)
        self.assertEqual(len(payload['fields']),1)
        self.assertIn('21:00 BST – 22:00 BST',payload['fields'][0]['value'])
        self.assertNotIn('Cancelled fixture',str(payload))
        self.assertNotIn('Private fixture',str(payload))
    def test_discord_embed_limits(self):
        rows=[event('CVY-'+str(i),notes='Required DLC: '+'x'*250)|{'title':'A'*240,'origin':'B'*200,'destination':'C'*200} for i in range(40)]
        payload=roadbook_embed(rows,NOW)
        self.assertLessEqual(len(payload['fields']),12)
        self.assertTrue(all(len(f['name'])<=256 and len(f['value'])<=1024 for f in payload['fields']))
        self.assertLess(sum(len(f['name'])+len(f['value']) for f in payload['fields']),5000)
        self.assertIn('see all convoys',payload['description'])
if __name__=='__main__':unittest.main()
