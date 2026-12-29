import os
import unittest
from types import SimpleNamespace as S
from unittest.mock import patch
import recruitment_ticket_bridge as r

class Role:
    def __init__(self,id,bot_id=None):
        self.id=id
        self.tags=S(bot_id=bot_id)
class Member:
    def __init__(self,id,roles,bot=False):
        self.id=id; self.roles=[Role(x) for x in roles]; self.bot=bot

class Channel:
    def __init__(self):
        self.id=100
        self.category_id=101
        self.applicant=Member(10,[r.JOINING_ROLE])
        self.bot=Member(20,[],True)
        self.default=Role(5); self.staff=Role(99); self.ticket_bot=Role(33,r.TICKET_TOOL_ID)
        self.guild=S(id=5,me=self.bot,default_role=self.default)
        self.overwrites={self.default:S(view_channel=False),self.applicant:S(view_channel=True),
                         self.staff:S(view_channel=True),self.ticket_bot:S(view_channel=True)}
        self.permissions=S(view_channel=True,send_messages=True,read_message_history=True,embed_links=True,attach_files=True)
    def permissions_for(self,m):return self.permissions

def marker(author_id=r.TICKET_TOOL_ID,bot=True,webhook=None,footer=r.MARKER,title="Start",desc=""):
    return S(author=S(id=author_id,bot=bot),webhook_id=webhook,embeds=[S(footer=S(text=footer),title=title,description=desc,fields=[])])

class Recruitment(unittest.TestCase):
    def setUp(self):
        self.patch=patch.dict(os.environ,{"AT_RECRUITMENT_TICKET_ENABLED":"YES"})
        self.patch.start(); self.addCleanup(self.patch.stop)
        self.c=Channel()
    def owner(self,expected=None):
        return r.private_owner(self.c,5,101,{99},expected)
    def test_verified_private_ticket(self):
        self.assertIs(self.owner(),self.c.applicant)
    def test_public_panel_denied(self):
        self.c.id=r.PANEL_CHANNEL; self.assertIsNone(self.owner())
    def test_wrong_guild_denied(self):
        self.c.guild.id=77; self.assertIsNone(self.owner())
    def test_wrong_category_denied(self):
        self.c.category_id=77; self.assertIsNone(self.owner())
    def test_everyone_denied(self):
        self.c.overwrites[self.c.default].view_channel=True; self.assertIsNone(self.owner())
    def test_unknown_human_denied(self):
        self.c.overwrites[Member(11,[])]=S(view_channel=True); self.assertIsNone(self.owner())
    def test_unknown_role_denied(self):
        self.c.overwrites[Role(11)]=S(view_channel=True); self.assertIsNone(self.owner())
    def test_joining_role_required(self):
        self.c.applicant.roles=[]; self.assertIsNone(self.owner())
    def test_driver_existing_ticket_after_finish(self):
        self.c.applicant.roles=[Role(r.DRIVER_ROLE)]
        self.assertIsNone(self.owner());self.assertIs(self.owner(expected=10),self.c.applicant)
    def test_wrong_owner_denied(self):
        self.assertIsNone(self.owner(expected=11))
    def test_no_bot_send_denied(self):
        self.c.permissions.send_messages=False; self.assertIsNone(self.owner())
    def test_trusted_marker_only(self):
        self.assertTrue(r.opening(marker()))
        self.assertFalse(r.opening(marker(author_id=123)))
        self.assertFalse(r.opening(marker(bot=False)))
        self.assertFalse(r.opening(marker(webhook=456)))
        self.assertFalse(r.opening(marker(footer="Other ticket")))
    def test_legacy_panel_13_exact(self):
        msg=marker(footer="A&T Transport Application",title="Step 1",desc="This is Step 1 on your journey to A&T Transport LTD.")
        msg.embeds[0].fields=[S(name="New Drivers to ETS2/ATS?",value="Use ?newdriver"),S(name="Familiar with ETS2/ATS?",value="Use ?currentdriver")]
        self.assertTrue(r.opening(msg));msg.embeds[0].fields=[];self.assertFalse(r.opening(msg))
    def test_disabled_by_default(self):
        with patch.dict(os.environ,{"AT_RECRUITMENT_TICKET_ENABLED":"NO"}):
            self.assertFalse(r.opening(marker())); self.assertIsNone(self.owner())

if __name__=="__main__": unittest.main()

class Integration(unittest.IsolatedAsyncioTestCase):
    def setup_register(self, *, accepted=True, existing=None, save=True, ticket=True):
        import ast
        from pathlib import Path
        from unittest.mock import AsyncMock,MagicMock
        import discord
        import unified_registration_workflow_v2 as registration
        from unittest.mock import patch
        self.addCleanup(patch.stopall)
        patch.object(registration,"enabled",return_value=True).start()
        patch.object(registration,"complete_if_ready",new=AsyncMock()).start()
        tree=ast.parse(Path("bot.py").read_text())
        fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="register_driver")
        fn.decorator_list=[]
        channel=MagicMock(id=111,mention="#private")
        channel.delete=AsyncMock()
        member=MagicMock(id=222,bot=False,mention="@applicant")
        created=MagicMock(id=333,mention="#verify")
        created.delete=AsyncMock()
        category=MagicMock(spec=discord.CategoryChannel)
        guild=MagicMock(id=55,me=MagicMock(),default_role=MagicMock())
        guild.get_channel.side_effect=lambda i: category if i==101 else (MagicMock(id=i,mention="#existing") if existing else None)
        guild.get_role.return_value=None
        guild.create_text_channel=AsyncMock(return_value=created)
        ctx=S(interaction=None,guild=guild,channel=channel if ticket else S(id=77),author=member,reply=AsyncMock(),defer=AsyncMock())
        bridge=S(enabled=lambda:True,identify=AsyncMock(return_value=True),welcome_on_arrival=AsyncMock())
        flow=S(send_recruitment_banner_once=AsyncMock())
        save_new=AsyncMock(return_value=save)
        ns={"discord":discord,"GUILD_ID":55,"ONBOARDING_CHANNEL_ID":77,"VERIFICATION_CATEGORY_ID":101,
            "VERIFICATION_STAFF_ROLE_IDS":set(),"db_pool":object(),"recruitment_ticket_bridge":bridge,
            "accepted_application_onboarding":S(permitted=AsyncMock(return_value=accepted),guidance=lambda:"application required"),
            "driver_already_linked":AsyncMock(return_value=False),"get_verification_by_user":AsyncMock(return_value=existing),
            "safe_channel_name":lambda x:"verify-222","save_new_verification":save_new,
            "save_existing_driver_verification_channel":AsyncMock(return_value=save),
            "unified_driver_profiles":S(begin_registration=AsyncMock()),"onboarding_flow":flow,
            "refresh_unified_registration":AsyncMock(),"log_verification":AsyncMock()}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),"register_test","exec"),ns)
        return ns,ctx,channel,created,bridge
    async def test_existing_ticket_is_not_recreated(self):
        n,c,t,new,bridge=self.setup_register()
        await n["register_driver"](c)
        c.guild.create_text_channel.assert_not_awaited()
        n["save_new_verification"].assert_awaited_once_with(222,111)
        bridge.welcome_on_arrival.assert_not_awaited()
        n['onboarding_flow'].send_recruitment_banner_once.assert_awaited_once_with(n['db_pool'],t,222)
        n["unified_driver_profiles"].begin_registration.assert_awaited_once_with(n["db_pool"],222,111)
    async def test_normal_verify_entry_still_creates_room(self):
        n,c,t,new,bridge=self.setup_register(ticket=False)
        await n["register_driver"](c)
        c.guild.create_text_channel.assert_awaited_once()
        n["save_new_verification"].assert_awaited_once_with(222,333)
        bridge.identify.assert_not_awaited()
    async def test_website_acceptance_still_blocks_ticket(self):
        n,c,t,new,bridge=self.setup_register(accepted=False)
        await n["register_driver"](c)
        n["save_new_verification"].assert_not_awaited()
        bridge.welcome_on_arrival.assert_not_awaited()
        n['onboarding_flow'].send_recruitment_banner_once.assert_not_awaited()
        n['refresh_unified_registration'].assert_not_awaited()
        c.guild.create_text_channel.assert_not_awaited()
    async def test_failed_save_does_not_delete_ticket(self):
        n,c,t,new,bridge=self.setup_register(save=False)
        await n["register_driver"](c)
        t.delete.assert_not_awaited()
        c.guild.create_text_channel.assert_not_awaited()
    async def test_existing_other_room_not_rebound(self):
        n,c,t,new,bridge=self.setup_register(existing={"status":"pending","verification_channel_id":444})
        await n["register_driver"](c)
        n["save_new_verification"].assert_not_awaited()
        n["save_existing_driver_verification_channel"].assert_not_awaited()
        c.guild.create_text_channel.assert_not_awaited()
    def test_special_receipt_only_for_ticket(self):
        import onboarding_flow
        self.assertIn("Recruitment will close this ticket",onboarding_flow.completion(True).description)
        self.assertIn("private room closes",onboarding_flow.completion().description)

class TicketEvents(unittest.IsolatedAsyncioTestCase):
    async def test_identify_exact_greeting(self):
        from unittest.mock import AsyncMock
        channel=Channel()
        async def hist(*args,**kwargs):
            yield marker(author_id=123)
            yield marker()
        channel.history=hist
        with patch.dict(os.environ,{"AT_RECRUITMENT_TICKET_ENABLED":"YES"}),patch.object(r,"adopted",new=AsyncMock(return_value=False)),patch.object(r,"mark",new=AsyncMock()) as mark:
            self.assertTrue(await r.identify(object(),channel,channel.applicant,5,101,{99}))
            mark.assert_awaited_once()
    async def test_other_ticket_not_adopted(self):
        from unittest.mock import AsyncMock
        channel=Channel()
        async def hist(*args,**kwargs):
            yield marker(footer="Other ticket")
            yield marker(author_id=123)
        channel.history=hist
        with patch.dict(os.environ,{"AT_RECRUITMENT_TICKET_ENABLED":"YES"}),patch.object(r,"adopted",new=AsyncMock(return_value=False)),patch.object(r,"mark",new=AsyncMock()) as mark:
            self.assertFalse(await r.identify(object(),channel,channel.applicant,5,101,{99}))
            mark.assert_not_awaited()

class ArrivalIsPosterOnly(unittest.IsolatedAsyncioTestCase):
    async def test_opening_posts_image_only_no_linking_message(self):
        from unittest.mock import AsyncMock, MagicMock
        c=Channel()
        flow=S(send_recruitment_banner_once=AsyncMock(return_value=True),send=AsyncMock(),panel=MagicMock())
        with patch.object(r,'mark',new=AsyncMock()) as mark:
            self.assertTrue(await r.welcome_on_arrival(object(),c,c.applicant,flow))
            mark.assert_awaited_once()
            flow.send_recruitment_banner_once.assert_awaited_once()
            flow.send.assert_not_awaited()
            flow.panel.assert_not_called()

    async def test_arrival_hook_does_not_start_registration(self):
        import ast
        from pathlib import Path
        from unittest.mock import AsyncMock, MagicMock
        from types import SimpleNamespace
        import unified_registration_workflow_v2 as registration
        c=Channel()
        msg=marker()
        msg.channel=c
        msg.guild=c.guild
        tree=ast.parse(Path('bot.py').read_text())
        fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='on_message')
        fn.decorator_list=[]
        # Execute the actual leading event hook and stop before unrelated logbooks.
        last=next(i for i,n in enumerate(fn.body) if isinstance(n,ast.If) and 'recruitment_ticket_bridge.opening(message)' in ast.unparse(n.test))
        fn.body=fn.body[:last+1]
        banner=AsyncMock(return_value=True)
        flow=S(send_recruitment_banner_once=banner,send=AsyncMock(),panel=MagicMock())
        ns={'db_pool':object(),'GUILD_ID':5,'VERIFICATION_CATEGORY_ID':101,
            'VERIFICATION_STAFF_ROLE_IDS':{99},'recruitment_ticket_bridge':r,
            'welcome_access_system':S(is_restricted=lambda _:False),'onboarding_flow':flow}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'arrival_test','exec'),ns)
        with patch.dict(os.environ,{'AT_RECRUITMENT_TICKET_ENABLED':'YES','AT_V2_ISOLATED_STAGING':'NO'}),patch.object(registration,'enabled',return_value=True),patch.object(r,'mark',new=AsyncMock()) as mark:
            await ns['on_message'](msg)
            mark.assert_awaited_once()
            banner.assert_awaited_once()
            flow.send.assert_not_awaited()
            flow.panel.assert_not_called()
