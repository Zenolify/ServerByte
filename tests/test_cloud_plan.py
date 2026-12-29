import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from admin_tools import AdminTools
import cloud_plan
import remote_settings
import server
import test_access

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    jwt = None

HOST = 'status.example.org'
CONFIG = dict(services={}, privateAccess=True, browserLogin=True, privateHost=HOST,
              cloudflareAccess=dict(team='example', audience='a'*64))


@unittest.skipUnless(jwt, 'optional cloudflare extra')
class GateTests(unittest.TestCase):
    start = test_access.AccessTests.start
    request = test_access.AccessTests.request

    @classmethod
    def setUpClass(cls):
        cls.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cls.signer.public_key()))
        cls.keys = {'keys':[dict(public, kid='current', alg='RS256', use='sig')]}

    def token(self, **overrides):
        now = int(time.time())
        payload = dict(iss='https://example.cloudflareaccess.com', aud=['a'*64], type='app',
                       iat=now, exp=now+300, email='viewer@example.org', sub='user')
        return ('Cf-Access-Jwt-Assertion',jwt.encode({**payload,**overrides}, self.signer,
                                                    algorithm='RS256', headers={'kid':'current'}))

    def test_published_origin_requires_valid_access_and_viewer(self):
        self.start(CONFIG)
        with patch.object(cloud_plan, '_fetch', return_value=self.keys) as fetch:
            valid = self.token()
            for extra in ([],[valid,valid],[self.token(aud='wrong')],[self.token(exp=1)],
                          [self.token(iss='https://wrong.example.org')],[self.token(type='org')]):
                self.assertEqual(self.request('GET','/login.html',host=HOST,extra=extra)[0],403)
            headers = [valid,('X-Forwarded-For','127.0.0.1')]
            self.assertEqual(self.request('GET','/login.html',extra=headers)[0],403)
            self.assertEqual(self.request('GET','/api/state',host=HOST,extra=headers)[0],401)
            response = self.request('POST','/api/login',host=HOST,origin='https://'+HOST,extra=headers,
                                    payload=dict(username='viewer',password=test_access.VIEW))
            self.assertEqual(response[0],204)
            cookie = ('Cookie',response[1]['Set-Cookie'].split(';')[0])
            self.assertEqual(self.request('GET','/api/state',host=HOST,extra=[cookie])[0],403)
            state=self.request('GET','/api/state',host=HOST,extra=headers+[cookie])
            self.assertTrue(json.loads(state[2])['readOnly'])
            self.assertEqual(self.request('GET','/api/insights3',host=HOST,extra=headers+[cookie])[0],403)
            self.assertEqual(self.request('POST','/api/remote-access',host=HOST,extra=headers+[cookie],
                                          origin='https://'+HOST,payload={'action':'detect'})[0],403)
            fetch.assert_called_once_with('https://example.cloudflareaccess.com/cdn-cgi/access/certs')


class PlanTests(unittest.TestCase):
    def test_inventory_opt_in_and_redaction(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(cloud_plan,'_fetch') as fetch:
            self.assertEqual(cloud_plan.inspect(HOST),{})
            fetch.assert_not_called()
            os.environ.update(SERVERBYTE_CF_READ_TOKEN='secret', SERVERBYTE_CF_ACCOUNT_ID='a'*32,
                              SERVERBYTE_CF_ZONE_ID='b'*32)
            fetch.side_effect=[dict(success=True,result=rows) for rows in (
                dict(account=dict(id='a'*32),name='example.org'),
                [dict(name=HOST,type='TXT',content='secret'),dict(name='other',type='CNAME',content='secret')],
                [dict(id='uuid',name='Home',credentials='secret')],
                [dict(domain=HOST,name='Gate',aud='aud')])]
            result = cloud_plan.inspect(HOST)
            self.assertNotIn('secret',json.dumps(result))
            self.assertEqual(result['tunnels'], [dict(id='uuid', name='Home')])
            self.assertEqual(result['applications'][0]['audience'],'aud')

    def test_confirmed_save_and_restore_maintains_other_settings(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
                'SERVERBYTE_VIEW_PASSWORD':test_access.VIEW,'SERVERBYTE_ADMIN_PASSWORD':test_access.ADMIN},clear=True):
            root=Path(d)
            path=root/'home.json'
            cfg=dict(services={},privateAccess=True,browserLogin=True,retentionDays=5)
            path.write_text(json.dumps(cfg))
            tools=AdminTools(SimpleNamespace(cfg=cfg,pet=SimpleNamespace(data_dir=root)),port=8000,config_path=path)
            access=server.Access(cfg)
            def submit(action, **payload):
                return remote_settings.handle(tools,access,dict(action=action,**payload))
            plan=submit('plan',mode='caddy',hostname=HOST)
            with self.assertRaises(ValueError):
                submit('save-route',saveId=plan['saveId'])
            path.write_text(json.dumps(dict(cfg,retentionDays=6)))
            with self.assertRaises(ValueError):
                submit('save-route',saveId=plan['saveId'],confirm=True)
            plan=submit('plan',mode='caddy',hostname=HOST)
            submit('save-route',saveId=plan['saveId'],confirm=True)
            self.assertEqual(json.loads(path.read_text())['privateHost'],HOST)
            submit('undo-route',confirm=True)
            self.assertEqual(json.loads(path.read_text()),dict(cfg,retentionDays=6))
