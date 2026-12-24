import unittest
from datetime import datetime,timedelta,timezone
from PIL import Image
from availability_calendar import monthly_snapshot
from availability_art import render_availability,board_key,board_alt

NOW=datetime(2026,12,24,8,tzinfo=timezone.utc)
EMPTY={'convoys':[],'calendarEvents':[]}
PUBLIC={'events':[]}
class ArtTests(unittest.TestCase):
    def test_board_key_stable_on_time_only_and_changes_on_real_date_or_booking(self):
        s=monthly_snapshot(EMPTY,PUBLIC,NOW)
        self.assertEqual(board_key(s),board_key(monthly_snapshot(EMPTY,PUBLIC,NOW+timedelta(minutes=1))))
        self.assertNotEqual(board_key(s),board_key(monthly_snapshot(EMPTY,PUBLIC,NOW+timedelta(days=1))))
        booked={'events':[dict(id='one',title='Fixture',depart_at='2027-01-06T20:00:00Z')]}
        changed=monthly_snapshot(EMPTY,booked,NOW)
        self.assertNotEqual(board_key(s),board_key(changed))
        self.assertIn('January 2027: 30 of 31 dates clear, 1 booked',board_alt(changed))
    def test_twelve_month_board_produces_valid_image_and_bounded_alt(self):
        snap=monthly_snapshot(EMPTY,PUBLIC,NOW)
        art=render_availability(snap)
        self.assertLess(len(art.getvalue()),8*1024*1024)
        with Image.open(art) as im:
            self.assertEqual((im.size,im.format),((1800,1720),'JPEG'));im.verify()
        self.assertLessEqual(len(board_alt(snap)),1024)
if __name__=='__main__':unittest.main()
