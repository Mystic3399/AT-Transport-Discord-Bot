import unittest
from calendar_layout import calendar_embeds, verify_layout, AVAILABILITY_TITLE

ROADBOOK = {"title":"A&T Event Roadbook", "description":"6 upcoming convoys",
            "fields":[{"name":"Example", "value":"Start → Finish", "inline":False}]}
BOARD = "at-availability-f461c1b1bb8e73.jpg"

class LayoutTests(unittest.TestCase):
    def test_explicit_order_and_image_consumption(self):
        layout = calendar_embeds(ROADBOOK, BOARD, "Checked today")
        self.assertEqual(len(layout), 3)
        self.assertEqual(layout[0]["image"]["url"],"attachment://live-calendar.jpg")
        self.assertEqual(layout[1],ROADBOOK)
        self.assertEqual(layout[2]["title"], AVAILABILITY_TITLE)
        self.assertEqual(layout[2]["image"]["url"], "attachment://"+BOARD)
        self.assertEqual(layout[2]["description"],"Checked today")
        actual = [layout[0]|{"image":{"url":"https://cdn.discordapp.com/attachments/1/2/live-calendar.jpg?ex=abc"}},ROADBOOK,layout[2]|{"image":{"url":"https://cdn.discordapp.com/attachments/1/3/"+BOARD+"?ex=xyz"}}]
        verify_layout(actual, layout)
        with self.assertRaises(RuntimeError):
            verify_layout([actual[2],actual[1],actual[0]], layout)
        with self.assertRaises(RuntimeError):
            verify_layout([actual[0],ROADBOOK|{"fields":[]},actual[2]], layout)
    def test_missing_board_and_delayed_sync(self):
        layout=calendar_embeds(ROADBOOK)
        self.assertEqual(len(layout),2)
        verify_layout(layout,layout)
        delayed=calendar_embeds(ROADBOOK,BOARD,"Availability sync delayed")
        self.assertEqual(delayed[-1]["description"],"Availability sync delayed")
if __name__ == "__main__":
    unittest.main()
