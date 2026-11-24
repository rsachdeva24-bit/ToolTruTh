"""Exchange a locally stored invite code. Never prints credentials or raw responses."""
from pathlib import Path
import sys
import httpx
from dotenv import dotenv_values, set_key, unset_key

ENV = Path(__file__).resolve().parents[1] / '.env'


def main():
    config = dotenv_values(ENV)
    code = config.get('BEDS24_INVITE_CODE')
    if not code:
        print('Add BEDS24_INVITE_CODE to backend/.env first.')
        return 2
    try:
        with httpx.Client(timeout=25, follow_redirects=False) as http:
            response = http.get('https://beds24.com/api/v2/authentication/setup', headers={'code':code,'accept':'application/json'})
            print(f'Authentication setup HTTP {response.status_code}.')
            data = response.json()
            if isinstance(data,dict) and isinstance(data.get('refreshToken'),str) and data['refreshToken']:
                set_key(ENV,'BEDS24_REFRESH_TOKEN',data['refreshToken'])
                unset_key(ENV,'BEDS24_INVITE_CODE')
                ENV.chmod(0o600)
                print('Refresh token saved privately to backend/.env. Invite code removed.')
                return 0
            # The supplied credential might already be a refresh token. Test it only
            # against the documented refresh endpoint and persist on verified success.
            response = http.get('https://beds24.com/api/v2/authentication/token', headers={'refreshToken':code,'accept':'application/json'})
            print(f'Refresh-token check HTTP {response.status_code}.')
            data=response.json()
            if isinstance(data,dict) and isinstance(data.get('token'),str) and data['token']:
                set_key(ENV,'BEDS24_REFRESH_TOKEN',code)
                unset_key(ENV,'BEDS24_INVITE_CODE')
                ENV.chmod(0o600)
                print('Supplied value verified as a refresh token and saved privately.')
                return 0
            print('Credential was not accepted as an invite code or refresh token. Generate a fresh invite code.')
            return 1
    except (httpx.HTTPError,ValueError):
        print('Beds24 verification unavailable. No credentials were printed.')
        return 1


if __name__=='__main__':
    raise SystemExit(main())
