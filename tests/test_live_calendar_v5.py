import hashlib
import io
import unittest
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image
from calendar_art import upcoming_events, render

ROOT=Path(__file__).resolve().parents[1]
NOW=datetime(2026,12,24,7,0,tzinfo=timezone.utc)
def event(id,depart,**kw):
    return dict(id=id,depart_at=depart,title='Fixture convoy '+id,origin='London',destination='Paris',server='Europe 1',meet_at='2026-12-25T19:00:00Z',**kw)

class CalendarTests(unittest.TestCase):
    def test_only_upcoming_unique_and_not_inactive_from_website(self):
        a=event('a','2026-12-25T20:00:00Z')
        b=event('b','2026-12-26T20:00:00Z')
        e=event('early','2026-12-24T20:00:00Z')
        rows=upcoming_events({'convoys':[b,a,event('old','2026-12-23T20:00:00Z'),event('cancelled','2026-12-26T20:00:00Z',event_status='cancelled'),event('broken','nonsense'),a],'nextConvoy':e},NOW)
        self.assertEqual([r['id'] for r in rows],['early','a','b'])
        self.assertNotIn('_banner',a)
        with self.assertRaises(ValueError):upcoming_events({'convoys':None},NOW)
    def test_original_five_asset_bytes_unchanged(self):
        want={
          'event':'adbf800419514582a77a16a73f9637c011bc09280e54cd384c73813feb4fe753',
          'footer':'d1bcfe831e1a3620804ca4ccca88003103139b9a1816037581f63da26223eb2a',
          'hero':'112900c520f957d1e0fe320ba24fae9b96542b471bc8163b3334ef35e66ed4f5',
          'info':'f3df629e19ccf80b9a3c6e4bee78253b61e800cd8ff9b2f8fae8b4c74a4e2fa7',
          'title':'1dc8b953299083c6e3d22edd7c359f56e5496182aa399b0e1e735b55fc25e00b',
        }
        for name,digest in want.items():
            self.assertEqual(hashlib.sha256((ROOT/'assets/live_calendar'/f'{name}.webp').read_bytes()).hexdigest(),digest)
    def test_live_calendar_image_and_empty_state_are_valid(self):
        b=io.BytesIO();Image.new('RGB',(640,360),'#133456').save(b,'PNG')
        rows=[event(str(n),f'2026-12-{25+n}T20:00:00Z',_banner=b.getvalue()) for n in range(7)]
        for data in (rows,[]):
            picture=render(data,NOW)
            self.assertLess(len(picture.getvalue()),8*1024*1024)
            with Image.open(picture) as im:
                self.assertEqual(im.size,(1800,1456));self.assertEqual(im.format,'JPEG');im.verify()

if __name__=='__main__':unittest.main()
