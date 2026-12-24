import unittest
from calendar_layout import calendar_embeds, verify_layout, AVAILABILITY_TITLE, embedded_attachment_data
ROADBOOK = {"title":"A&T Event Roadbook", "description":"6 upcoming convoys",
            "fields":[{"name":"Example", "value":"Start → Finish", "inline":False}]}
BOARD = "at-availability-f461c1b1bb8e73.jpg"

class LayoutTests(unittest.TestCase):
    def test_explicit_order_and_single_attachment(self):
        layout = calendar_embeds(ROADBOOK, BOARD, "Checked today")
        self.assertEqual(len(layout), 2)
        self.assertEqual(layout[0],ROADBOOK)
        self.assertEqual(layout[1]["title"], AVAILABILITY_TITLE)
        self.assertEqual(layout[1]["image"]["url"], "attachment://"+BOARD)
        self.assertEqual(layout[1]["description"],"Checked today")
        actual = [ROADBOOK,layout[1]|{"image":{"url":"https://cdn.discordapp.com/attachments/1/3/"+BOARD+"?ex=xyz"}}]
        verify_layout(actual, layout)
        with self.assertRaises(RuntimeError):
            verify_layout(list(reversed(actual)),layout)
        with self.assertRaises(RuntimeError):
            verify_layout([ROADBOOK|{"fields":[]},actual[1]],layout)
    def test_hidden_attachment_reference_must_match_channel_and_filename(self):
        url="https://cdn.discordapp.com/attachments/1/3/"+BOARD+"?ex=xyz"
        embed={"image":{"url":url,"width":1800,"height":1720}}
        data=embedded_attachment_data([embed],1)
        self.assertEqual((data["id"],data["filename"],data["url"]),("3",BOARD,url))
        self.assertIsNone(embedded_attachment_data([embed],2))
        self.assertIsNone(embedded_attachment_data([{"image":{"url":url.replace("cdn.discordapp.com","evil.test")}}],1))
        self.assertIsNone(embedded_attachment_data([{"image":{"url":url.replace(BOARD,"other.jpg")}}],1))
    def test_missing_board_and_delayed_sync(self):
        layout=calendar_embeds(ROADBOOK)
        self.assertEqual(len(layout),1)
        verify_layout(layout,layout)
        delayed=calendar_embeds(ROADBOOK,BOARD,"Availability sync delayed")
        self.assertEqual(delayed[-1]["description"],"Availability sync delayed")
if __name__ == "__main__":
    unittest.main()
