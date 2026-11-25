from fastapi.testclient import TestClient
from main import app
from routers import google_auth as g
from urllib.parse import urlsplit, parse_qs
import pytest

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('GOOGLE_CLIENT_ID','test-client')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET','test-secret')
    monkeypatch.setenv('GOOGLE_REDIRECT_URI','https://testserver/auth/google/callback')
    monkeypatch.setenv('GOOGLE_ADMIN_EMAILS','rsachdeva_be24@thapar.edu')
    return TestClient(app, base_url='https://testserver')

def test_start(client):
    r=client.get('/auth/google/start',follow_redirects=False)
    q=parse_qs(urlsplit(r.headers['location']).query)
    assert q['code_challenge_method']==['S256']
    assert 'HttpOnly' in r.headers['set-cookie'] and 'Secure' in r.headers['set-cookie']
    assert 'client_secret' not in q

def test_bad_state_never_calls_google(client,monkeypatch):
    client.get('/auth/google/start',follow_redirects=False)
    monkeypatch.setattr(g.httpx,'post',lambda *a,**k: pytest.fail('Google called for invalid state'))
    assert client.get('/auth/google/callback?code=x&state=bad').status_code==401

@pytest.mark.parametrize('email,expected',[('rsachdeva_be24@thapar.edu',200),('other@thapar.edu',401)])
def test_email_allowlist(client,monkeypatch,email,expected):
    r=client.get('/auth/google/start',follow_redirects=False)
    state=parse_qs(urlsplit(r.headers['location']).query)['state'][0]
    class Result:
        def raise_for_status(self): pass
        def json(self):return {'id_token':'mock'}
    monkeypatch.setattr(g.httpx,'post',lambda *a,**k:Result())
    monkeypatch.setattr(g,'verify_identity',lambda *a:{'email':email})
    r=client.get('/auth/google/callback',params={'code':'one-time','state':state})
    assert r.status_code==expected
    assert r.headers['cache-control']=='no-store'
    assert ('sessionStorage.setItem' in r.text)==(expected==200)

def test_identity_rejects_nonce_and_unverified_email(monkeypatch):
    class Keys:
        def json(self):return {}
    monkeypatch.setattr(g.httpx,'get',lambda *a,**k:Keys())
    for values in ({'nonce':'wrong','email_verified':True},{'nonce':'right','email_verified':False}):
        monkeypatch.setattr(g.jwt,'decode',lambda *a,**k:{'iss':'https://accounts.google.com',**values})
        with pytest.raises(ValueError):g.verify_identity('token','client','right')

def test_google_only_disables_password(client,monkeypatch):
    monkeypatch.setenv('GOOGLE_ONLY_LOGIN','true')
    assert client.post('/auth/login',json={'username':'admin','password':'anything'}).status_code==403


def test_start_moves_to_callback_domain_before_setting_cookie(client):
    r=client.get('https://other.example/auth/google/start',follow_redirects=False)
    assert r.headers['location']=='https://testserver/auth/google/start'
    assert 'set-cookie' not in r.headers


def test_google_id_token_access_token_binding(monkeypatch):
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    from jose import jwt, JWTError
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
    claims={'sub':'google-user','aud':'client','iss':'https://accounts.google.com',
        'exp':int(time.time())+300,'nonce':'nonce','email_verified':True}
    encoded=jwt.encode(claims,private,algorithm='RS256',access_token='google-access')
    class Keys:
        def json(self):return public
    monkeypatch.setattr(g.httpx,'get',lambda *a,**k:Keys())
    # Reproduces the previous rejection when access_token was omitted.
    with pytest.raises(JWTError):g.verify_identity(encoded,'client','nonce')
    assert g.verify_identity(encoded,'client','nonce','google-access')['sub']=='google-user'
    with pytest.raises(JWTError):g.verify_identity(encoded,'client','nonce','wrong-access')
    with pytest.raises(ValueError):g.verify_identity(encoded,'client','wrong-nonce','google-access')
