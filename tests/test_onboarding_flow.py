from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import pytest
import onboarding_flow as flow


def view(steam='Not Linked',tracker=False):
    return dict(steam_status=steam,accounts={
        'trucksbook':dict(status='Linked' if tracker else 'Not Linked',display_name='Driver',account_id='123'),
        'trucky':dict(status='Not Linked',display_name=None,account_id=None)})


def test_stages_only_show_the_next_required_action():
    assert flow.stage(view())==1
    assert '!linksteam' in flow.instruction(view()).description
    assert '!trucksbook' not in flow.instruction(view()).description
    assert flow.stage(view('Verified'))==2
    assert '!trucky YOUR_ID' in flow.instruction(view('Verified')).description
    assert flow.stage(view('Verified',True))==3
    assert '!confirm' in flow.instruction(view('Verified',True)).description
    assert '/change truck' in flow.completion().description


class DB:
    def __init__(self):
        self.phase=0;self.welcome=None;self.failure=None
        self.recruitment_banner=None;self.welcome_banner=None;self.completion=None
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    transaction=lambda self:self
    acquire=lambda self:self
    async def execute(self,sql,*args):
        if 'SET welcome_message_id' in sql:self.welcome=args[2]
        if 'SET phase=' in sql:self.phase=args[2];self.failure=None
        if 'SET last_failure_key=' in sql:self.failure=args[2]
        if 'SET recruitment_banner_message_id=' in sql:self.recruitment_banner=args[2]
        if 'SET welcome_banner_message_id=' in sql:self.welcome_banner=args[2]
        if 'SET completion_message_id=' in sql:self.completion=args[2]
    async def fetchrow(self,*args):
        return dict(phase=self.phase,welcome_message_id=self.welcome,
            recruitment_banner_message_id=self.recruitment_banner,
            welcome_banner_message_id=self.welcome_banner,completion_message_id=self.completion)
    async def fetchval(self,*args):return self.failure


@pytest.mark.asyncio
async def test_welcome_then_steam_then_tracking_and_no_repeats_after_restart():
    db=DB();channel=SimpleNamespace(id=2,send=AsyncMock(return_value=SimpleNamespace(id=4)))
    send=AsyncMock(return_value=SimpleNamespace(id=3))
    with patch.object(flow,'send',send):
        await flow.advance(db,channel,1,view())
        assert ['WELCOME' in c.args[1].title for c in send.call_args_list]==[True,False]
        await flow.advance(db,channel,1,view())
        assert send.await_count==2
        await flow.advance(db,channel,1,view('Verified'))
        assert 'STEAM VERIFIED' in send.call_args_list[2].args[1].title
        assert 'STEP 2' in send.call_args_list[3].args[1].title
        await flow.advance(db,channel,1,view('Verified',True))
        assert 'STEP 3' in send.call_args_list[-1].args[1].title
        assert send.await_count==5
        await flow.advance(db,channel,1,view('Verified',True))
        assert send.await_count==5


@pytest.mark.asyncio
async def test_failed_steam_callback_is_deduplicated():
    db=DB();channel=SimpleNamespace(id=2)
    with patch.object(flow,'send',AsyncMock()) as send:
        await flow.failure(db,channel,1,'expired','state1:expired')
        await flow.failure(db,channel,1,'expired','state1:expired')
        assert send.await_count==1
        assert '!linksteam' in send.call_args.args[1].description


@pytest.mark.asyncio
async def test_recruitment_banner_before_first_embed_only_once(tmp_path):
    db=DB(); events=[]
    (tmp_path/flow.RECRUITMENT_BANNER).write_bytes(b"test image")
    class Channel:
        id=2
        async def send(self,**kwargs):
            f=kwargs.get('file')
            events.append(('banner' if f else 'embed', f.filename if f else kwargs['embed'].title))
            if f:f.close()
            return SimpleNamespace(id=len(events))
    channel=Channel()
    with patch.object(flow,'ART',tmp_path):
        # register_driver posts first; the unified room refresh may try again.
        assert await flow.send_recruitment_banner_once(db,channel,1)
        await flow.advance(db,channel,1,view())
        await flow.advance(db,channel,1,view())
        assert not await flow.send_recruitment_banner_once(db,channel,1)
    assert events[0]==('banner',flow.RECRUITMENT_BANNER)
    assert events[1][0]=='embed' and 'WELCOME' in events[1][1]
    assert events[2][0]=='embed' and 'STEP 1' in events[2][1]
    assert len(events)==3
    assert db.recruitment_banner==1


@pytest.mark.asyncio
async def test_existing_room_does_not_gain_late_recruitment_banner(tmp_path):
    db=DB();db.welcome=123
    (tmp_path/flow.RECRUITMENT_BANNER).write_bytes(b"test image")
    channel=SimpleNamespace(id=2,send=AsyncMock())
    with patch.object(flow,'ART',tmp_path):
        assert not await flow.send_recruitment_banner_once(db,channel,1)
    channel.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_completion_banner_and_embed_durable_and_retries_do_not_duplicate(tmp_path):
    db=DB();events=[]
    (tmp_path/flow.WELCOME_BANNER).write_bytes(b"test image")
    class Channel:
        id=2
        async def send(self,**kwargs):
            f=kwargs.get('file')
            events.append((f.filename if f else kwargs['embed'].title,kwargs['nonce']))
            if f:f.close()
            return SimpleNamespace(id=len(events))
    channel=Channel()
    with patch.object(flow,'ART',tmp_path):
        assert await flow.send_completion_once(db,channel,1)
        assert not await flow.send_completion_once(db,channel,1)
    assert events[0]==(flow.WELCOME_BANNER,'w2')
    assert 'REGISTERED' in events[1][0] and events[1][1]=='c2'
    assert len(events)==2 and db.welcome_banner==1 and db.completion==2


@pytest.mark.asyncio
async def test_failed_embed_retry_does_not_repeat_welcome_banner(tmp_path):
    db=DB(); events=[]
    (tmp_path/flow.WELCOME_BANNER).write_bytes(b"test image")
    class Channel:
        id=2
        async def send(self,**kwargs):
            f=kwargs.get('file')
            if f:
                events.append(f.filename); f.close()
                return SimpleNamespace(id=1)
            events.append('embed')
            if events.count('embed')==1:raise RuntimeError('transient embed failure')
            return SimpleNamespace(id=2)
    channel=Channel()
    with patch.object(flow,'ART',tmp_path):
        with pytest.raises(RuntimeError,match='transient'):
            await flow.send_completion_once(db,channel,1)
        assert await flow.send_completion_once(db,channel,1)
    assert events==[flow.WELCOME_BANNER,'embed','embed']


@pytest.mark.asyncio
async def test_intermediate_embed_never_attaches_logo_or_thumbnail(tmp_path):
    (tmp_path/'steam.png').write_bytes(b"test guide")
    channel=SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=1)))
    with patch.object(flow,'ART',tmp_path):
        plain=flow.panel('progress','test')
        await flow.send(channel,plain)
        kwargs=channel.send.await_args.kwargs
        assert 'file' not in kwargs and 'files' not in kwargs
        assert not plain.thumbnail.url
        guide=flow.panel('guide','test')
        await flow.send(channel,guide,visual='steam')
        kwargs=channel.send.await_args.kwargs
        assert kwargs['file'].filename=='steam.png'
        assert 'files' not in kwargs and not guide.thumbnail.url
        assert guide.image.url=='attachment://steam.png'
        kwargs['file'].close()


@pytest.mark.asyncio
async def test_banner_upload_failure_does_not_block_success_embed(tmp_path):
    db=DB();events=[]
    (tmp_path/flow.WELCOME_BANNER).write_bytes(b"test image")
    class Channel:
        id=2
        async def send(self,**kwargs):
            f=kwargs.get('file')
            if f:
                f.close()
                events.append('banner attempt')
                raise OSError('temporary image upload or file problem')
            events.append('completion embed')
            return SimpleNamespace(id=2)
    with patch.object(flow,'ART',tmp_path):
        assert await flow.send_completion_once(db,Channel(),1)
        assert not await flow.send_completion_once(db,Channel(),1)
    assert events==['banner attempt','completion embed']
    assert db.welcome_banner is None and db.completion==2
