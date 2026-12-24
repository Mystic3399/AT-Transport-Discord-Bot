import unittest
from datetime import datetime, date, timezone
from availability_calendar import availability_embeds, monthly_snapshot,calendar_grid

UTC=timezone.utc
NOW=datetime(2026,12,24,7,53,tzinfo=UTC)
def convoy(i,when,**kw):return dict(id=i,title='Convoy '+i,depart_at=when,**kw)
def event(i,start,end,**kw):return dict(id=i,title='Event '+i,starts_at=start,ends_at=end,**kw)
def source(convoys=None,events=None):return dict(convoys=convoys or [],calendarEvents=events or [])

class AvailabilityTests(unittest.TestCase):
    def test_rolling_year_and_real_unique_remaining_dates(self):
        one=convoy('a','2027-01-06T20:00:00Z')
        two=convoy('b','2027-01-06T21:00:00Z')
        past=convoy('old','2026-12-04T21:00:00Z')
        cancelled=convoy('c','2027-01-07T21:00:00Z',event_status='cancelled')
        hidden=convoy('private','2027-01-08T21:00:00Z',visibility='private')
        anniversary=event('ann','2027-08-24T20:00:00Z','2027-08-24T21:00:00Z')
        snap=monthly_snapshot(source([one,two,past,cancelled,hidden],[anniversary]),{'events':[one]},NOW)
        self.assertEqual(len(snap['months']),12)
        self.assertEqual(snap['months'][0]['month'],'December 2026')
        self.assertEqual(snap['months'][0]['remaining'],8)
        self.assertEqual(snap['months'][0]['booked'],0)
        self.assertEqual(snap['months'][1]['booked'],1)
        self.assertEqual(snap['months'][1]['clear'],30)
        self.assertEqual(len(snap['scheduled'][date(2027,1,6)]),2)
        self.assertEqual(snap['months'][8]['booked'],1)
        self.assertEqual(snap['months'][-1]['month'],'November 2027')
        self.assertNotIn(date(2027,1,7),snap['scheduled'])
        self.assertNotIn(date(2027,1,8),snap['scheduled'])
    def test_traffic_light_thresholds_and_today_markers(self):
        days=[convoy(str(n),f'2026-12-{n:02d}T20:00:00Z') for n in range(24,32)]
        for count,want in [(0,'open'),(4,'limited'),(8,'full')]:
            snap=monthly_snapshot(source(days[:count]),{'events':[]},NOW)
            self.assertEqual(snap['months'][0]['status'],want)
        extra=convoy('second','2026-12-24T23:00:00Z')
        grid=calendar_grid(monthly_snapshot(source([days[0],extra]),{'events':[]},NOW))
        self.assertIn('24#>',grid)
    def test_uk_calendar_dates_and_end_exclusive_midnight(self):
        now=datetime(2027,3,31,23,1,tzinfo=UTC) # Apr 1 BST
        overnight=event('x','2027-04-01T21:00:00Z','2027-04-01T23:00:00Z') # midnight BST
        late=convoy('late','2027-04-03T23:30:00Z') # Apr 4 BST
        s=monthly_snapshot(source([late],[overnight]),{'events':[]},now)
        self.assertEqual(s['today'],date(2027,4,1))
        self.assertEqual(s['months'][0]['booked'],2)
        self.assertNotIn(date(2027,4,2),s['scheduled'])
        self.assertIn(date(2027,4,4),s['scheduled'])
    def test_no_false_clear_dates_if_feed_missing_or_at_capacity(self):
        with self.assertRaises(ValueError):monthly_snapshot(source(),{},NOW)
        snap=monthly_snapshot(source(),{'events':[convoy(str(i),'2027-01-06T20:00:00Z') for i in range(100)]},NOW)
        self.assertEqual(snap['months'][0]['status'],'unknown')
    def test_discord_payload_is_bounded_and_timestamped(self):
        rows=[convoy(str(i),'2026-12-25T19:00:00Z')|{'title':'Long event '+str(i)+' '+'x'*120} for i in range(20)]
        embeds,s=availability_embeds(source(rows),{'events':[]},NOW)
        self.assertEqual(len(embeds),2)
        self.assertIn('December 2026',embeds[0]['title'])
        self.assertIn('November 2027',embeds[1]['description'])
        self.assertIn('Published schedule only',embeds[1]['description'])
        self.assertEqual(embeds[1]['timestamp'],NOW.isoformat())
        self.assertLessEqual(len(embeds[0]['fields'][0]['value']),1024)
        self.assertIn('more events on the website',embeds[0]['fields'][0]['value'])

if __name__=='__main__':unittest.main()
