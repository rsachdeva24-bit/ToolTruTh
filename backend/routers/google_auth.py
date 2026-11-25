"""Google OpenID Connect admin sign-in; credentials never reach the browser."""
import base64
import hashlib
import html
import json
import os
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jose import jwt, JWTError
from sqlalchemy.orm import Session
from auth import SECRET, create_token, hash_password
from database import get_db
from models import Admin

router = APIRouter(prefix='/auth/google', tags=['auth'])
COOKIE = 'tooltruth_google_flow'


def settings():
    client = os.getenv('GOOGLE_CLIENT_ID', '')
    secret = os.getenv('GOOGLE_CLIENT_SECRET', '')
    redirect = os.getenv('GOOGLE_REDIRECT_URI', '')
    emails = {e.strip().lower() for e in os.getenv('GOOGLE_ADMIN_EMAILS', '').split(',') if e.strip()}
    if not client or not secret or not emails or urlsplit(redirect).scheme != 'https':
        raise HTTPException(503, 'Google admin sign-in is not configured.')
    return client, secret, redirect, emails


@router.get('/config')
def config():
    try:
        settings()
        return {'enabled': True}
    except HTTPException:
        return {'enabled': False}


@router.get('/start')
def start(request: Request):
    client, _, redirect, _ = settings()
    canonical = urlsplit(redirect)
    # The state cookie must be created on the same host as Google's callback.
    # Never use an untrusted Host header as a redirect destination.
    if request.url.hostname != canonical.hostname:
        response = RedirectResponse(f"{canonical.scheme}://{canonical.netloc}/auth/google/start")
        response.headers['Cache-Control'] = 'no-store'
        return response
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    payload = {'state': state, 'nonce': nonce, 'verifier': verifier,
               'aud': 'google-login-flow', 'exp': int(time.time()) + 600}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    query = urlencode(dict(client_id=client, redirect_uri=redirect, response_type='code',
        scope='openid email', state=state, nonce=nonce, code_challenge=challenge,
        code_challenge_method='S256', prompt='select_account'))
    response = RedirectResponse('https://accounts.google.com/o/oauth2/v2/auth?' + query)
    response.set_cookie(COOKIE, jwt.encode(payload, SECRET, algorithm='HS256'),
        max_age=600, httponly=True, secure=True, samesite='lax', path='/auth/google')
    response.headers['Cache-Control'] = 'no-store'
    return response


def verify_identity(encoded, client, nonce, access_token=None):
    keys = httpx.get('https://www.googleapis.com/oauth2/v3/certs', timeout=15).json()
    claims = jwt.decode(encoded, keys, algorithms=['RS256'], audience=client, access_token=access_token,
        options={'require_exp': True, 'require_sub': True, 'require_aud': True})
    if claims.get('iss') not in ('https://accounts.google.com', 'accounts.google.com'):
        raise ValueError('Invalid issuer')
    if claims.get('nonce') != nonce or claims.get('email_verified') is not True:
        raise ValueError('Unverified identity')
    return claims


@router.get('/callback')
def callback(request: Request, code: str = '', state: str = '', db: Session = Depends(get_db)):
    client, secret, redirect, emails = settings()
    stage = 'state'
    try:
        flow = jwt.decode(request.cookies.get(COOKIE, ''), SECRET, algorithms=['HS256'], audience='google-login-flow')
        if not code or not state or not secrets.compare_digest(state, flow['state']):
            raise ValueError('Invalid login state')
        stage = 'token_exchange'
        result = httpx.post('https://oauth2.googleapis.com/token', data=dict(
            client_id=client, client_secret=secret, redirect_uri=redirect, code=code,
            grant_type='authorization_code', code_verifier=flow['verifier']), timeout=20)
        result.raise_for_status()
        stage = 'identity_verification'
        tokens = result.json()
        identity = verify_identity(tokens['id_token'], client, flow['nonce'], tokens.get('access_token'))
        email = identity.get('email', '').lower()
        stage = 'email_access'
        if email not in emails:
            raise ValueError('Email not authorized')
    except (JWTError, ValueError, KeyError, httpx.HTTPError):
        messages = {
            'state': 'The login cookie is missing, expired, or does not match. Start again on teamtooltruth.cv in the same browser tab.',
            'token_exchange': 'Google rejected the code exchange. Check the deployed Google Client ID, Client secret, and exact callback URL.',
            'identity_verification': 'Google identity verification failed. Start a fresh sign-in; if it persists, contact the administrator.',
            'email_access': 'This Google email is not approved. Choose the email configured in GOOGLE_ADMIN_EMAILS.',
        }
        # Fixed diagnostic codes only: never log codes, cookies, tokens or identities.
        import logging
        logging.getLogger(__name__).warning('Google admin sign-in failed at %s', stage)
        response = HTMLResponse('<h1>Sign-in failed</h1><p>' + messages[stage]
            + '</p><p>Diagnostic: ' + stage + '</p><a href="/auth/google/start">Try again</a>', status_code=401)
    else:
        admin = db.query(Admin).filter(Admin.username == email).first()
        if admin is None:
            admin = Admin(username=email, password_hash=hash_password(secrets.token_urlsafe(48)))
            db.add(admin)
            db.commit()
        token = json.dumps(create_token(admin.username))
        nonce = secrets.token_urlsafe(24)
        response = HTMLResponse('<!doctype html><title>Signing in</title><p>Signing in…</p>'
            + f'<script nonce="{html.escape(nonce)}">sessionStorage.setItem("tooltruth_admin_token",{token});location.replace("/admin/dashboard.html");</script>')
        response.headers['Content-Security-Policy'] = f"default-src 'none'; script-src 'nonce-{nonce}'; base-uri 'none'; frame-ancestors 'none'"
    response.delete_cookie(COOKIE, path='/auth/google', secure=True, httponly=True, samesite='lax')
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response
