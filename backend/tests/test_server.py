"""Real HTTP requests against the C server; no Python server or third-party packages."""
import concurrent.futures
import base64
import contextlib
import http.client
import hashlib
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

EXE = pathlib.Path(sys.argv[1]).resolve()
sys.argv = sys.argv[:1]
ADMIN = 'test-only-admin-token-' + 'a' * 32
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lJ8AAAAASUVORK5CYII=')
PROOF_HEADERS = {'Content-Type': 'image/png', 'X-Document-Type': 'student_card', 'X-Verification-Consent': '1'}


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=EXE.parent)
        self.addCleanup(self.temp.cleanup)
        self.cwd = pathlib.Path(self.temp.name)
        self.db = self.cwd / '기록.sqlite3'
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.process = None
        self.addCleanup(self.stop)
        self.start()
        self.call('POST', '/api/universities', {'id': 1, 'name': '서울대학교'}, token=ADMIN, expected=201)
        self.call('POST', '/api/universities', {'id': 2, 'name': '연세대학교'}, token=ADMIN, expected=201)

    def start(self):
        env = dict(os.environ, CR_ADMIN_TOKEN=ADMIN, CR_ALLOWED_ORIGIN='http://localhost:5173,https://localhost',
                   CR_CLIENT_IP_HEADER='CF-Connecting-IP', CR_SEED_UNIVERSITIES=getattr(self, 'seed_catalog', '0'))
        self.log = open(self.cwd / 'server.log', 'ab')
        self.process = subprocess.Popen([str(EXE), str(self.db), f'127.0.0.1:{self.port}'],
                                        cwd=self.cwd, env=env, stdout=self.log, stderr=self.log)
        for _ in range(100):
            if self.process.poll() is not None:
                self.log.close()
                self.fail((self.cwd / 'server.log').read_text(encoding='utf-8', errors='replace'))
            try:
                self.call('GET', '/health')
                return
            except (OSError, http.client.HTTPException):
                time.sleep(.05)
        self.fail('Server failed to become healthy')

    def stop(self):
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
            self.process = None
        if getattr(self, 'log', None) and not self.log.closed:
            self.log.close()

    def call(self, method, path, body=None, token=None, expected=200, headers=None, raw=None):
        h = dict(headers or {})
        if token:
            h['Authorization'] = 'Bearer ' + token
        if body is not None or raw is not None:
            h.setdefault('Content-Type', 'application/json')
        data = raw if raw is not None else json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            connection.request(method, path, data, h)
            response = connection.getresponse()
            payload = response.read()
            self.assertEqual(response.status, expected, (method, path, payload))
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            return json.loads(payload) if payload else None
        finally:
            connection.close()

    def register(self, name='runner', university=1, verified=True):
        account = self.call('POST', '/api/auth/register',
                         {'nickname': name, 'password': 'Strong-pass-123!', 'university_id': university}, expected=201)
        if verified:
            proof = self.upload(account['token'])
            self.review(proof['id'])
            account.update(self.call('GET', '/api/me', token=account['token']))
        return account

    def upload(self, token, expected=201):
        return self.call('POST', '/api/me/university-verifications', raw=PNG, headers=PROOF_HEADERS, token=token, expected=expected)

    def review(self, request_id, decision='approved', expected=200):
        return self.call('POST', f'/api/admin/university-verifications/{request_id}/decision',
                         {'decision': decision, 'reviewer': '담당자', 'reason': '학교와 제출 서류 확인' if decision == 'approved' else '학교명이 다릅니다'},
                         token=ADMIN, expected=expected)

    def test_admin_account_lifecycle(self):
        password = 'fixture-admin-password-2026'
        command = [str(EXE), '--create-admin', str(self.db), 'admin']
        for exit_code in (0, 3):
            result = subprocess.run(command, input=password+'\n', text=True, capture_output=True)
            self.assertEqual(result.returncode, exit_code)
            self.assertNotIn(password, result.stdout + result.stderr)

        root = '/api/admin/university-verifications'
        login = '/api/admin/auth/login'
        self.call('POST', login, {'username': 'admin', 'password': 'wrong'}, expected=401)
        self.call('POST', login, {'username': 'unknown', 'password': password}, expected=401)
        token = self.call('POST', login, {'username': 'admin', 'password': password})['token']
        account = self.register(verified=False)
        self.call('GET', root, token=account['token'], expected=403)
        self.call('GET', '/api/me', token=token, expected=401)
        proof = self.upload(account['token'])
        self.call('GET', root, token=token)
        self.call('POST', f"{root}/{proof['id']}/decision",
                  {'decision': 'approved', 'reviewer': 'spoof', 'reason': 'confirmed'}, token=token)
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT reviewer FROM verification_audit WHERE action=?',
                                          ('approved',)).fetchone(), ('admin',))
        self.call('POST', '/api/admin/auth/logout', {}, token=token, expected=204)
        self.call('GET', root, token=token, expected=403)
        self.call('GET', root, token=ADMIN)
        for _ in range(9):
            self.call('POST', login, {'username': 'admin', 'password': 'wrong'}, expected=401)
        self.call('POST', login, {'username': 'admin', 'password': password}, expected=429)

    def test_admin_password_reset_revokes_sessions(self):
        old, new = 'fixture-admin-password-2026', 'replacement-admin-secret-2026'
        subprocess.run([str(EXE), '--create-admin', str(self.db), 'admin'], input=old+'\n', text=True, capture_output=True, check=True)
        login = '/api/admin/auth/login'
        token = self.call('POST', login, {'username': 'admin', 'password': old})['token']
        reset = [str(EXE), '--reset-admin-password', str(self.db)]
        self.assertEqual(subprocess.run(reset + ['nobody'], input=new+'\n', text=True, capture_output=True).returncode, 3)
        self.assertEqual(subprocess.run(reset + ['admin'], input='short\n', text=True, capture_output=True).returncode, 2)
        result = subprocess.run(reset + ['admin'], input=new+'\n', text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(new, result.stdout + result.stderr)
        self.call('GET', '/api/admin/university-verifications', token=token, expected=403)
        self.call('POST', login, {'username': 'admin', 'password': old}, expected=401)
        self.call('POST', login, {'username': 'admin', 'password': new})

    def proof_image(self, request_id, token, admin=False, expected=200):
        root = '/api/admin/university-verifications' if admin else '/api/me/university-verifications'
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            connection.request('GET', f'{root}/{request_id}/image', headers={'Authorization': 'Bearer '+token})
            response = connection.getresponse()
            payload = response.read()
            self.assertEqual(response.status, expected, payload)
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            return payload
        finally:
            connection.close()

    def run_body(self, key='run-1', start=1000, degrees=.001, seconds=60):
        return {'key': key, 'points': [{'timestamp': start, 'latitude': 0, 'longitude': 0},
                                       {'timestamp': start + seconds, 'latitude': 0, 'longitude': degrees}]}

    def test_registration_login_session_and_privacy(self):
        account = self.register('달리는학생')
        self.assertEqual(account['university_name'], '서울대학교')
        self.assertEqual(len(account['token']), 64)
        self.call('GET', '/api/me', expected=401)
        self.call('GET', '/api/me', token='b' * 64, expected=401)
        self.call('POST', '/api/auth/login', {'nickname': '달리는학생', 'password': 'wrong-password'}, expected=401)
        login = self.call('POST', '/api/auth/login', {'nickname': '달리는학생', 'password': 'Strong-pass-123!'})
        self.assertEqual(self.call('GET', '/api/me', token=login['token'])['id'], account['id'])
        other = self.register('other', 2)
        run = self.call('POST', '/api/runs', self.run_body(), token=login['token'], expected=201)
        self.call('GET', '/api/me/runs/' + str(run['id']), token=other['token'], expected=404)
        self.assertEqual(self.call('GET', '/api/me/runs', token=other['token']), [])
        detail = self.call('GET', '/api/me/runs/' + str(run['id']), token=login['token'])
        self.assertEqual(len(detail['points']), 2)
        self.call('POST', '/api/auth/logout', {}, token=login['token'], expected=204)
        self.call('GET', '/api/me', token=login['token'], expected=401)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            salt, password_hash = db.execute('select salt,password_hash from members limit 1').fetchone()
            self.assertEqual(len(salt), 16)
            self.assertEqual(len(password_hash), 32)
            self.assertEqual(password_hash, hashlib.pbkdf2_hmac('sha256', b'Strong-pass-123!', salt, 600000))
            stored_token_hash = db.execute('select token_hash from sessions where member_id=?', (account['id'],)).fetchone()[0]
            self.assertEqual(stored_token_hash, hashlib.sha256(account['token'].encode()).digest())
            self.assertNotIn(account['token'].encode(), self.db.read_bytes())

    def test_real_multi_user_aggregation(self):
        a, b, c = self.register('runnera'), self.register('runnerb'), self.register('runnerc', 2)
        first = self.call('POST', '/api/runs', self.run_body('a1'), token=a['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('a2', start=1100), token=a['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('b1'), token=b['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('c1', degrees=.002, seconds=120), token=c['token'], expected=201)
        rows = self.call('GET', '/api/rankings?from=1000&to=2000')
        self.assertEqual([row['university_id'] for row in rows], [2, 1])
        self.assertEqual(rows[1]['participants'], 2)
        self.assertEqual(rows[1]['runs'], 3)
        self.assertAlmostEqual(rows[1]['average_distance_m'], first['distance_m'] * 1.5)
        # Shared DB, exact interval boundaries, and sessions survive restart.
        self.stop()
        self.start()
        self.assertEqual(self.call('GET', '/api/rankings?from=1000&to=2000'), rows)
        self.assertEqual(len(self.call('GET', '/api/me/runs', token=a['token'])), 2)
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=1000')[0]['participants'], 0)
        stats = self.call('GET', '/api/me/stats?from=0&to=2000', token=a['token'])
        self.assertEqual(stats['accepted_runs'], 2)

    def test_single_university_stats_keep_global_rank_and_verification_rules(self):
        a, b = self.register('runnera'), self.register('runnerb', 2)
        unverified = self.register('unverified', verified=False)
        self.call('POST', '/api/runs', self.run_body('a'), token=a['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('b', degrees=.002, seconds=120), token=b['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('not-counted', degrees=.003, seconds=120), token=unverified['token'], expected=201)
        self.call('POST', '/api/universities', {'id': 3, 'name': '비활동대학교'}, token=ADMIN, expected=201)
        rows = self.call('GET', '/api/rankings?from=0&to=2000')
        for row in rows:
            result = self.call('GET', f"/api/universities/{row['university_id']}/stats?from=0&to=2000")
            self.assertEqual(result, row)
        self.assertEqual(self.call('GET', '/api/universities/1/stats?from=0&to=2000')['rank'], 2)
        empty = self.call('GET', '/api/universities/3/stats?from=0&to=2000')
        self.assertEqual((empty['participants'], empty['distance_m'], empty['rank']), (0, 0, 3))
        self.assertEqual(self.call('GET', '/api/universities/1/stats?from=0&to=1000')['runs'], 0)
        for bad in ('0', '-1', '01', '2147483648', '9999999999999999999999999999', 'abc'):
            self.call('GET', f'/api/universities/{bad}/stats?from=0&to=2000', expected=404)
        self.call('GET', '/api/universities/999/stats?from=0&to=2000', expected=404)
        self.call('GET', '/api/universities/1/stats', expected=400)
        self.call('GET', '/api/universities/1/stats?from=2000&to=0', expected=400)
        self.call('POST', '/api/universities/1/stats?from=0&to=2000', {}, expected=405)

    def test_idempotency_overlap_and_owner(self):
        token = self.register()['token']
        body = self.run_body()
        first = self.call('POST', '/api/runs', body, token=token, expected=201)
        retry = self.call('POST', '/api/runs', body, token=token)
        self.assertEqual(first['id'], retry['id'])
        self.call('POST', '/api/runs', self.run_body(degrees=.002), token=token, expected=409)
        self.call('POST', '/api/runs', self.run_body('different-key'), token=token, expected=409)
        self.call('POST', '/api/runs', self.run_body('overlap', start=1030), token=token, expected=409)
        body = self.run_body('inject', start=2000)
        body['member_id'] = 999
        self.call('POST', '/api/runs', body, token=token, expected=400)
        self.assertEqual(len(self.call('GET', '/api/me/runs', token=token)), 1)

    def test_abnormal_records_and_bad_gps(self):
        token = self.register()['token']
        for key, degrees, seconds, flag in [('teleport', .1, 1, 1), ('bicycle', .002, 30, 2), ('gap', .001, 121, 8)]:
            body = self.run_body(key, degrees=degrees, seconds=seconds)
            run = self.call('POST', '/api/runs', body, token=token, expected=201)
            self.assertFalse(run['accepted'])
            self.assertTrue(run['flags'] & flag)
        rows = self.call('GET', '/api/rankings?from=0&to=2000')
        self.assertEqual(rows[0]['distance_m'], 0)
        self.assertEqual(rows[0]['rank'], rows[1]['rank'])
        for field, value in [('timestamp', 1000), ('latitude', 91), ('longitude', '127')]:
            body = self.run_body('invalid')
            body['points'][1][field] = value
            self.call('POST', '/api/runs', body, token=token, expected=400)
        self.call('POST', '/api/runs', self.run_body('future', start=int(time.time())+1000), token=token, expected=400)
        self.call('GET', '/api/rankings?from=2000&to=1000', expected=400)

    def test_concurrent_submissions_exactly_once(self):
        token = self.register()['token']
        body = self.run_body()
        def submit(_):
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
            connection.request('POST', '/api/runs', json.dumps(body), {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token})
            response = connection.getresponse()
            result = (response.status, json.loads(response.read()))
            connection.close()
            return result
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(submit, range(8)))
        self.assertEqual(sum(status == 201 for status, _ in results), 1)
        self.assertEqual(sum(status == 200 for status, _ in results), 7)
        self.assertEqual(len({body['id'] for _, body in results}), 1)
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['runs'], 1)

    def test_admin_profile_and_constraints(self):
        self.call('POST', '/api/universities', {'id': 3, 'name': 'Unauthorized'}, expected=403)
        self.call('POST', '/api/universities', {'id': 1, 'name': 'Duplicate'}, token=ADMIN, expected=409)
        self.call('POST', '/api/auth/register', {'nickname': 'bad', 'password': 'Strong-pass-123!', 'university_id': 99}, expected=400)
        token = self.register()['token']
        self.call('POST', '/api/auth/register', {'nickname': 'runner', 'password': 'Strong-pass-123!', 'university_id': 1}, expected=409)
        me = self.call('PATCH', '/api/me', {'nickname': '새이름', 'university_id': 2}, token=token)
        self.assertEqual(me['university_id'], 2)
        self.call('POST', '/api/runs', self.run_body(), token=token, expected=201)
        self.call('PATCH', '/api/me', {'university_id': 1}, token=token, expected=409)
        self.call('PATCH', '/api/me', {'university_id': 2}, token=token)
        self.call('PATCH', '/api/me', {'nickname': '다시변경'}, token=token)
        for name in ['x', 'a' * 13, '가' * 13, 'run ner', 'run_ner', '러너!', 'ㄱㄴ', 'runner😀']:
            self.call('POST', '/api/auth/register', {'nickname': name, 'password': 'Strong-pass-123!', 'university_id': 1}, expected=400)
            self.call('PATCH', '/api/me', {'nickname': name}, token=token, expected=400)
        self.call('POST', '/api/auth/register', {'nickname': 'Run2가' + '나' * 7, 'password': 'Strong-pass-123!', 'university_id': 1}, expected=201)

    def test_parallel_distinct_runs_no_lost_updates(self):
        token = self.register()['token']
        def submit(i):
            return self.call('POST', '/api/runs', self.run_body(f'parallel-{i}', start=1000+i*100), token=token, expected=201)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(submit, range(12)))
        row = self.call('GET', '/api/rankings?from=0&to=5000')[0]
        self.assertEqual(row['runs'], 12)
        self.assertEqual(row['participants'], 1)
        self.assertAlmostEqual(row['distance_m'], sum(r['distance_m'] for r in results))

    def test_ranking_ties_and_pagination(self):
        self.call('POST', '/api/universities', {'id': 3, 'name': '빈대학'}, token=ADMIN, expected=201)
        a, b = self.register('runnera'), self.register('runnerb', 2)
        self.call('POST', '/api/runs', self.run_body(), token=a['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body(), token=b['token'], expected=201)
        rows = self.call('GET', '/api/rankings?from=0&to=2000')
        self.assertEqual([row['rank'] for row in rows], [1, 1, 3])
        self.assertEqual([row['university_id'] for row in rows], [1, 2, 3])
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000&limit=1&offset=1'), [rows[1]])

    def test_auth_rate_limit(self):
        for _ in range(30):
            self.call('POST', '/api/auth/login', {}, expected=400)
        self.call('POST', '/api/auth/login', {}, expected=429)

    def test_json_cors_and_http_contract(self):
        self.call('GET', '/api/universities', headers={'Origin': 'https://evil.example'}, expected=403)
        self.call('OPTIONS', '/api/runs', headers={'Origin': 'http://localhost:5173'}, expected=204)
        self.call('GET', '/not-found', expected=404)
        self.call('POST', '/api/auth/register', raw=b'{"nickname":"a","nickname":"b"}', expected=400)
        self.call('POST', '/api/auth/register', raw=b'{"nickname":"a\\u0000b"}', expected=400)
        self.call('POST', '/api/auth/register', raw=b'{} trailing', expected=400)
        self.call('POST', '/api/auth/register', raw=b'{}', headers={'Content-Type': 'text/plain'}, expected=415)
        self.call('POST', '/api/auth/register', raw=b'{}', headers={'Content-Length': '2097153'}, expected=413)
        self.call('GET', '/api/rankings?from=0&to=2000&limit=0', expected=400)
        self.call('GET', '/api/rankings?from=0&from=1&to=2000', expected=400)

    def test_expired_token(self):
        token = self.register()['token']
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE sessions SET expires_at=0')
            db.commit()
        self.call('GET', '/api/me', token=token, expected=401)

    def test_online_backup(self):
        token = self.register()['token']
        self.call('POST', '/api/runs', self.run_body(), token=token, expected=201)
        backup = self.cwd / 'backup.sqlite3'
        tool = pathlib.Path(__file__).resolve().parent.parent / 'tools' / 'backup.py'
        p = subprocess.run([sys.executable, str(tool), str(self.db), str(backup)], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        with contextlib.closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute('select count(*) from runs').fetchone()[0], 1)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        p = subprocess.run([sys.executable, str(tool), str(self.db), str(backup)], capture_output=True)
        self.assertNotEqual(p.returncode, 0)

    def test_unverified_run_then_manual_approval_and_revocation(self):
        account = self.register(verified=False)
        token = account['token']
        self.assertEqual(account['verification_status'], 'not_submitted')
        run = self.call('POST', '/api/runs', self.run_body(), token=token, expected=201)
        self.assertTrue(run['accepted'])
        self.assertFalse(run['counts_for_university'])
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['runs'], 0)
        proof = self.upload(token)
        self.assertEqual(proof['status'], 'pending')
        self.assertEqual(self.call('GET', '/api/me', token=token)['verification_status'], 'pending')
        self.review(proof['id'])
        self.assertTrue(self.call('GET', '/api/me', token=token)['university_verified'])
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['runs'], 1)
        self.assertTrue(self.call('GET', '/api/me/runs', token=token)[0]['counts_for_university'])
        self.proof_image(proof['id'], ADMIN, admin=True, expected=410)
        self.upload(token, expected=409)
        self.call('POST', f"/api/admin/university-verifications/{proof['id']}/revoke",
                  {'reviewer': '다른담당자', 'reason': '오승인 정정'}, token=ADMIN)
        self.assertFalse(self.call('GET', '/api/me', token=token)['university_verified'])
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['runs'], 0)
        self.assertEqual(len(self.call('GET', '/api/me/runs', token=token)), 1)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('select count(*) from verification_audit').fetchone()[0], 2)
            self.assertIsNone(db.execute('select image from university_verifications').fetchone()[0])

    def test_proof_access_rejection_and_resubmission(self):
        a, b = self.register('runnera', verified=False), self.register('runnerb', verified=False)
        proof = self.upload(a['token'])
        self.assertEqual(self.proof_image(proof['id'], a['token']), PNG)
        self.assertEqual(self.proof_image(proof['id'], ADMIN, admin=True), PNG)
        self.proof_image(proof['id'], b['token'], expected=404)
        self.proof_image(proof['id'], b['token'], admin=True, expected=403)
        self.call('GET', '/api/admin/university-verifications', token=a['token'], expected=403)
        self.call('POST', f"/api/admin/university-verifications/{proof['id']}/decision",
                  {'decision': 'approved', 'reviewer': 'fake', 'reason': 'fake'}, token=a['token'], expected=403)
        self.upload(a['token'], expected=409)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE university_verifications SET submitted_at=? WHERE id=?', (int(time.time())-2*86400, proof['id']))
            db.commit()
        self.upload(a['token'], expected=409)  # still pending after 24h, before 7-day expiry
        self.review(proof['id'], 'rejected')
        self.assertEqual(self.call('GET', '/api/me', token=a['token'])['verification_status'], 'rejected')
        self.proof_image(proof['id'], a['token'], expected=410)
        second = self.upload(a['token'])
        self.assertNotEqual(second['id'], proof['id'])
        self.review(second['id'])

    def test_expiry_cancel_and_university_change_invalidate_proof(self):
        token = self.register(verified=False)['token']
        proof = self.upload(token)
        self.call('PATCH', '/api/me', {'university_id': 2}, token=token)
        self.review(proof['id'], expected=409)
        self.proof_image(proof['id'], token, expected=410)
        proof = self.upload(token)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE university_verifications SET expires_at=0 WHERE id=?', (proof['id'],))
            db.commit()
        self.assertEqual(self.call('GET', '/api/me', token=token)['verification_status'], 'expired')
        self.proof_image(proof['id'], token, expected=410)
        proof = self.upload(token)
        self.call('POST', f"/api/me/university-verifications/{proof['id']}/cancel", {}, token=token)
        self.assertEqual(self.call('GET', '/api/me', token=token)['verification_status'], 'cancelled')
        self.proof_image(proof['id'], token, expected=410)

    def test_proof_input_validation(self):
        token = self.register(verified=False)['token']
        root = '/api/me/university-verifications'
        self.call('POST', root, raw=PNG, headers=PROOF_HEADERS, expected=401)
        self.call('POST', root, raw=b'<svg>bad</svg>', headers=PROOF_HEADERS, token=token, expected=400)
        self.call('POST', root, raw=PNG, headers={'Content-Type': 'image/png', 'X-Document-Type': 'student_card'}, token=token, expected=400)
        self.call('POST', root, raw=PNG, headers=dict(PROOF_HEADERS, **{'Content-Type': 'image/jpeg'}), token=token, expected=400)
        self.call('POST', root, raw=b'bad', headers=dict(PROOF_HEADERS, **{'Content-Length': '5242881'}), token=token, expected=413)
        self.call('PATCH', '/api/me', {'university_verified': True}, token=token, expected=400)
        self.assertEqual(self.call('GET', root, token=token), [])

    def test_verification_history_pagination_and_validation(self):
        a = self.register('runnera', verified=False)
        b = self.register('runnerb', verified=False)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            for account, count in ((a, 103), (b, 3)):
                db.executemany('INSERT INTO university_verifications '
                    '(member_id,university_id,document_type,status,mime,image_hash,submitted_at,expires_at,consent_version) '
                    "VALUES(?,1,'student_card','rejected','image/png',?,1000,2000,1)",
                    [(account['id'], bytes(32)) for _ in range(count)])
            own_ids = [r[0] for r in db.execute('SELECT id FROM university_verifications WHERE member_id=? ORDER BY id DESC', (a['id'],))]
            all_ids = [r[0] for r in db.execute('SELECT id FROM university_verifications ORDER BY submitted_at,id')]
            db.commit()
        root = '/api/me/university-verifications'
        self.assertEqual([r['id'] for r in self.call('GET', root, token=a['token'])], own_ids[:20])
        self.assertEqual([r['id'] for r in self.call('GET', root+'?limit=100&offset=20', token=a['token'])], own_ids[20:])
        admin = '/api/admin/university-verifications?status=rejected'
        self.assertEqual([r['id'] for r in self.call('GET', admin, token=ADMIN)], all_ids[:100])
        tail = self.call('GET', admin+'&limit=100&offset=100', token=ADMIN)
        self.assertEqual([r['id'] for r in tail], all_ids[100:])
        self.assertEqual(self.call('GET', root+'?offset=1000000', token=a['token']), [])
        for invalid in ('limit=0', 'limit=101', 'limit=-1', 'limit=1.5', 'offset=-1',
                        'offset=1000001', 'offset=999999999999999999999999999999999', 'limit=%201', 'offset=%2B1'):
            self.call('GET', root+'?'+invalid, token=a['token'], expected=400)
            self.call('GET', admin+'&'+invalid, token=ADMIN, expected=400)
        self.call('GET', admin+'&limit=1&limit=2', token=ADMIN, expected=400)
        self.call('GET', admin+'&offset=100', token=a['token'], expected=403)

    def test_admin_can_revoke_approval_after_first_hundred(self):
        account = self.register(verified=False)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            # Generate independent approved members without spending 101 password KDFs.
            for i in range(101):
                member_id = db.execute('INSERT INTO members '
                    '(nickname,university_id,salt,password_hash,iterations,created_at,university_verified_at) '
                    'SELECT ?,university_id,salt,password_hash,iterations,created_at,1000 FROM members WHERE id=?',
                    (f'approved-{i}', account['id'])).lastrowid
                db.execute('INSERT INTO university_verifications '
                    '(member_id,university_id,document_type,status,mime,image_hash,submitted_at,expires_at,consent_version) '
                    "VALUES(?,1,'student_card','approved','image/png',?,1000,2000,1)", (member_id, bytes(32)))
            db.commit()
        root = '/api/admin/university-verifications'
        self.assertEqual(len(self.call('GET', root+'?status=approved', token=ADMIN)), 100)
        tail = self.call('GET', root+'?status=approved&offset=100', token=ADMIN)
        self.assertEqual(len(tail), 1)
        result = self.call('POST', f"{root}/{tail[0]['id']}/revoke",
                          {'reviewer': '담당자', 'reason': '오승인 정정'}, token=ADMIN)
        self.assertEqual(result['status'], 'revoked')
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertIsNone(db.execute('SELECT university_verified_at FROM members WHERE id=?', (tail[0]['member_id'],)).fetchone()[0])

    def test_verification_detail_owner_access_and_admin_audit_history(self):
        account = self.register(verified=False)
        other = self.register('other', verified=False)
        proof = self.upload(account['token'])
        own = f"/api/me/university-verifications/{proof['id']}"
        admin = f"/api/admin/university-verifications/{proof['id']}"
        self.assertEqual(self.call('GET', own, token=account['token']), proof)
        self.assertEqual(self.call('GET', admin, token=ADMIN), proof)
        self.call('GET', own, expected=401)
        self.call('GET', own, token=other['token'], expected=404)
        self.call('GET', admin, token=account['token'], expected=403)
        self.call('GET', '/api/me/university-verifications/99999', token=account['token'], expected=404)
        self.call('POST', own, {}, token=account['token'], expected=405)
        self.assertEqual(self.call('GET', admin+'/audit', token=ADMIN), [])
        self.review(proof['id'])
        self.review(proof['id'], expected=409)
        self.call('POST', admin+'/revoke', {'reviewer': '정정담당자', 'reason': '오승인 정정'}, token=ADMIN)
        rows = self.call('GET', admin+'/audit', token=ADMIN)
        self.assertEqual([row['action'] for row in rows], ['approved', 'revoked'])
        self.assertEqual([row['reviewer'] for row in rows], ['담당자', '정정담당자'])
        self.assertEqual(rows[1]['reason'], '오승인 정정')
        self.assertTrue(all(row['request_id'] == proof['id'] and row['member_id'] == account['id'] for row in rows))
        self.assertEqual(set(rows[0]), {'id', 'request_id', 'member_id', 'action', 'reviewer', 'reason', 'created_at'})
        self.assertEqual(self.call('GET', admin+'/audit?limit=1&offset=1', token=ADMIN), rows[1:])
        self.assertEqual(self.call('GET', admin+'/audit?offset=100', token=ADMIN), [])
        for query in ('limit=0', 'limit=101', 'offset=-1', 'offset=1000001'):
            self.call('GET', admin+'/audit?'+query, token=ADMIN, expected=400)
        self.call('GET', admin+'/audit', token=account['token'], expected=403)
        self.call('GET', own+'/audit', token=account['token'], expected=404)
        self.call('GET', '/api/admin/university-verifications/99999/audit', token=ADMIN, expected=404)
        self.call('POST', admin+'/audit', {}, token=ADMIN, expected=405)
        self.assertEqual(self.call('GET', own, token=account['token'])['status'], 'revoked')
        self.proof_image(proof['id'], account['token'], expected=410)

    def test_automatic_expiration_audit_on_restart_and_concurrent_requests(self):
        account = self.register(verified=False)
        first = self.upload(account['token'])
        self.stop()
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE university_verifications SET expires_at=0 WHERE id=?', (first['id'],))
            db.commit()
        self.start()  # startup maintenance must write the same audit as request maintenance
        second = self.upload(account['token'])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE university_verifications SET expires_at=0 WHERE id=?', (second['id'],))
            db.commit()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertTrue(all(r['status'] == 'ok' for r in pool.map(lambda _: self.call('GET', '/health'), range(8))))
        for proof in (first, second):
            path = f"/api/admin/university-verifications/{proof['id']}"
            rows = self.call('GET', path+'/audit', token=ADMIN)
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]['action'], rows[0]['reviewer'], rows[0]['reason']),
                             ('expired', 'system', 'review_window_expired'))
            self.assertEqual(self.call('GET', path, token=ADMIN)['status'], 'expired')
            self.proof_image(proof['id'], account['token'], expected=410)

    def test_university_changes_audit_pending_and_approved_cancellations(self):
        account = self.register(verified=False)
        first = self.upload(account['token'])
        self.call('PATCH', '/api/me', {'university_id': 2}, token=account['token'])
        second = self.upload(account['token'])
        self.review(second['id'])
        self.call('PATCH', '/api/me', {'university_id': 2}, token=account['token'])  # unchanged school
        self.call('PATCH', '/api/me', {'university_id': 1}, token=account['token'])
        for proof, expected in ((first, ['cancelled']), (second, ['approved', 'cancelled'])):
            path = f"/api/admin/university-verifications/{proof['id']}/audit"
            rows = self.call('GET', path, token=ADMIN)
            self.assertEqual([row['action'] for row in rows], expected)
            self.assertEqual((rows[-1]['reviewer'], rows[-1]['reason']), ('member', 'university_changed'))
            self.proof_image(proof['id'], account['token'], expected=410)
        self.assertFalse(self.call('GET', '/api/me', token=account['token'])['university_verified'])

    def test_audit_failure_rolls_back_review_school_change_and_expiration(self):
        account = self.register(verified=False)
        proof = self.upload(account['token'])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TRIGGER block_audit BEFORE INSERT ON verification_audit BEGIN SELECT RAISE(ABORT,'test audit failure'); END")
            db.commit()
        self.review(proof['id'], expected=500)
        self.call('PATCH', '/api/me', {'university_id': 2}, token=account['token'], expected=500)
        profile = self.call('GET', '/api/me', token=account['token'])
        self.assertEqual(profile['university_id'], 1)
        self.assertFalse(profile['university_verified'])
        self.assertEqual(self.proof_image(proof['id'], account['token']), PNG)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE university_verifications SET expires_at=0 WHERE id=?', (proof['id'],))
            db.commit()
        self.call('GET', '/health', expected=503)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT status,image FROM university_verifications WHERE id=?', (proof['id'],)).fetchone(), ('pending', PNG))
            self.assertEqual(db.execute('SELECT count(*) FROM verification_audit').fetchone()[0], 0)
            db.execute('DROP TRIGGER block_audit')
            db.commit()
        self.call('GET', '/health')
        rows = self.call('GET', f"/api/admin/university-verifications/{proof['id']}/audit", token=ADMIN)
        self.assertEqual([row['action'] for row in rows], ['expired'])

    def test_two_reviewers_cannot_overwrite_decision(self):
        token = self.register(verified=False)['token']
        proof = self.upload(token)
        def approve(_):
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
            connection.request('POST', f"/api/admin/university-verifications/{proof['id']}/decision",
                               json.dumps({'decision': 'approved', 'reviewer': 'operator', 'reason': 'checked'}),
                               {'Content-Type': 'application/json', 'Authorization': 'Bearer '+ADMIN})
            response = connection.getresponse()
            status = response.status
            response.read()
            connection.close()
            return status
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(approve, range(2))), [200, 409])

    def test_official_catalog_seed_search_and_stable_existing_ids(self):
        self.stop()
        self.seed_catalog = '1'
        self.start()
        rows = self.call('GET', '/api/universities')
        self.assertEqual(len(rows), 385)
        query = urllib.parse.urlencode({'q': '서울대학교', 'region': '서울특별시'})
        row = self.call('GET', '/api/universities?'+query)[0]
        self.assertEqual(row['id'], 1)  # existing member FK IDs must never be renumbered
        self.assertEqual(row['kind'], '대학교')
        alias = urllib.parse.urlencode({'q': '국립강릉원주대학교'})
        self.assertEqual(self.call('GET', '/api/universities?'+alias)[0]['name'], '강원대학교')
        closed = urllib.parse.urlencode({'q': '서남대학교'})
        self.assertEqual(self.call('GET', '/api/universities?'+closed), [])
        self.stop()
        self.start()
        self.assertEqual(len(self.call('GET', '/api/universities')), 385)

    def test_v1_database_upgrade_preserves_users_tokens_runs(self):
        account = self.register()
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        self.stop()
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('DROP TABLE verification_audit')
            db.execute('DROP TABLE university_verifications')
            db.execute('ALTER TABLE members DROP COLUMN university_verified_at')
            for column in ('kind', 'regions_json', 'aliases_json', 'campuses_json', 'source_date'):
                db.execute('ALTER TABLE universities DROP COLUMN '+column)
            db.execute('PRAGMA user_version=1')
            db.commit()
        self.start()
        self.assertEqual(self.call('GET', '/api/me', token=account['token'])['id'], account['id'])
        self.assertEqual(self.call('GET', '/api/me', token=account['token'])['verification_status'], 'not_submitted')
        self.assertEqual(len(self.call('GET', '/api/me/runs', token=account['token'])), 1)
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['runs'], 0)
        proof = self.upload(account['token'])
        self.review(proof['id'])
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['runs'], 1)

    def test_backups_exclude_identity_photos_without_changing_live_data(self):
        token = self.register(verified=False)['token']
        proof = self.upload(token)
        backup = self.cwd / 'private-backup.sqlite3'
        tool = pathlib.Path(__file__).resolve().parent.parent / 'tools' / 'backup.py'
        p = subprocess.run([sys.executable, str(tool), str(self.db), str(backup)], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        with contextlib.closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute('SELECT status,image FROM university_verifications').fetchone(), ('cancelled', None))
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)
        self.assertEqual(self.proof_image(proof['id'], token), PNG)
        self.stop()
        self.db = backup
        self.start()
        self.call('GET', '/api/me', token=token, expected=401)

    def test_strict_json_grammar_and_unicode(self):
        invalid = [b'{"id":03,"name":"bad"}', b'{"id":4.,"name":"bad"}',
                   b'{"id":+4,"name":"bad"}', b'{"id":.4,"name":"bad"}',
                   b'{"id":4e,"name":"bad"}', b'{"id":4e+,"name":"bad"}',
                   b'{\x0b"id":4,"name":"bad"}', b'{"id":4,"name":"\xff"}',
                   b'{"id":4,"name":"\xed\xa0\x80"}', b'{"id":4,"name":"\xc0\xaf"}',
                   b'{"id":4,"name":"bad\\u0000tail"}', b'{"id":4,"name":"bad\x00tail"}',
                   b'{"id":4,"name":"bad\\x41"}', b'{"id":4,"name":"\\uD800"}']
        for body in invalid:
            with self.subTest(body=body):
                self.call('POST', '/api/universities', raw=body, token=ADMIN, expected=400)
        result = self.call('POST', '/api/universities', raw=b'{"id":4e0,"name":"\\uD83C\\uDFC3 University"}', token=ADMIN, expected=201)
        self.assertEqual(result['name'], '🏃 University')
        self.assertEqual(len(self.call('GET', '/api/universities')), 3)

    def test_query_and_path_encoding_reject_truncation(self):
        invalid = ['/api/rankings?from=0%00junk&to=2000', '/api/me/runs?limit=1%00junk',
                   '/api/universities?q=%', '/api/universities?q=%2', '/api/universities?q=%GG',
                   '/api/universities?q=%ff', '/api/universities?q=%c0%af', '/api/universities?q=%0d',
                   '/api/universities?q=%7f', '/api/universities%00suffix', '/api%2funiversities']
        for path in invalid:
            with self.subTest(path=path):
                self.call('GET', path, expected=400)
        query = urllib.parse.urlencode({'q': '서울대학교'})
        self.assertEqual(self.call('GET', '/api/universities?'+query)[0]['id'], 1)

    def test_duplicate_headers_and_request_framing(self):
        cases = [
            ['Content-Length: +2'], ['Content-Length: 2junk'],
            ['Content-Length: 2', 'content-length: 2'],
            ['Transfer-Encoding: chunked', 'Content-Length: 2'],
            ['Content-Length: 2', 'Authorization: Bearer '+ADMIN, 'authorization: Bearer '+ADMIN],
            ['Content-Length: 2', 'Origin: http://localhost:5173', 'Origin: http://localhost:5173'],
            ['Content-Length: 2', 'Content-Type: application/json'],
            ['Content-Length: 2', 'Host: localhost'],
        ]
        for headers in cases:
            with self.subTest(headers=headers):
                with socket.create_connection(('127.0.0.1', self.port), timeout=5) as sock:
                    request = '\r\n'.join(['POST /api/universities HTTP/1.1', 'Host: localhost',
                                           'Content-Type: application/json', *headers, 'Connection: close', '', '{}'])
                    sock.sendall(request.encode('ascii'))
                    response = http.client.HTTPResponse(sock)
                    response.begin()
                    self.assertEqual(response.status, 400)
                    response.read()

    def test_protected_routes_authenticate_before_reading_body(self):
        # Do not send the advertised body: rejection must not wait for 15s timeout.
        for method, path, expected in [('POST', '/api/universities', 403), ('POST', '/api/admin/university-verifications/1/decision', 403),
                               ('POST', '/api/runs', 401), ('POST', '/api/me/university-verifications', 401), ('POST', '/api/auth/logout', 401),
                               ('POST', '/api/auth/logout-all', 401), ('PATCH', '/api/me/password', 401), ('DELETE', '/api/me', 401)]:
            with self.subTest(method=method, path=path), socket.create_connection(('127.0.0.1', self.port), timeout=3) as sock:
                sock.sendall(f'{method} {path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 1000000\r\nConnection: close\r\n\r\n'.encode('ascii'))
                response = http.client.HTTPResponse(sock)
                response.begin()
                self.assertEqual(response.status, expected)
                response.read()

    def test_maximum_gps_request_survives_parser_budget(self):
        token = self.register()['token']
        points = [{'timestamp': 1000+i, 'latitude': 0, 'longitude': i*.000001} for i in range(20000)]
        result = self.call('POST', '/api/runs', {'key': 'maximum-points', 'points': points}, token=token, expected=201)
        self.assertGreater(result['distance_m'], 2000)

    def test_cancel_and_logout_require_empty_object(self):
        token = self.register(verified=False)['token']
        proof = self.upload(token)
        self.call('POST', f"/api/me/university-verifications/{proof['id']}/cancel", {'ignored': True}, token=token, expected=400)
        self.assertEqual(self.call('GET', '/api/me', token=token)['verification_status'], 'pending')
        self.call('POST', '/api/auth/logout', {'ignored': True}, token=token, expected=400)
        self.call('GET', '/api/me', token=token)

    def test_invalid_server_configuration_does_not_create_database(self):
        cases = [('8080', 'http://localhost:5173'), ('127.0.0.1:0', 'http://localhost:5173'),
                 ('127.0.0.1:65536', 'http://localhost:5173'), ('256.0.0.1:8080', 'http://localhost:5173')]
        cases += [('127.0.0.1:8080', origin) for origin in ['http://', 'https://localhost/path', 'https://user@localhost',
                  'http://localhost:0', 'http://localhost:abc', 'http://localhost/', 'http://local host', 'null',
                  'http://a,', ',http://a', 'http://a,,http://b', 'http://a, http://b', ','.join(['http://a'] * 9)]]
        for index, (listen, origin) in enumerate(cases):
            with self.subTest(listen=listen, origin=origin):
                db = self.cwd / f'invalid-{index}.sqlite3'
                result = subprocess.run([str(EXE), str(db), listen], env=dict(os.environ, CR_ALLOWED_ORIGIN=origin, CR_ADMIN_TOKEN=ADMIN),
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(db.exists())
        db = self.cwd / 'invalid-ip-header.sqlite3'
        result = subprocess.run([str(EXE), str(db), '127.0.0.1:8080'], env=dict(os.environ, CR_ALLOWED_ORIGIN='http://localhost:5173',
                                CR_ADMIN_TOKEN=ADMIN, CR_CLIENT_IP_HEADER='X-Real-IP'), capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(db.exists())

    def test_concurrent_fresh_database_migration(self):
        database = self.cwd / 'concurrent.sqlite3'
        processes, ports = [], []
        env = dict(os.environ, CR_SEED_UNIVERSITIES='0', CR_ADMIN_TOKEN=ADMIN, CR_ALLOWED_ORIGIN='http://localhost:5173')
        with contextlib.closing(sqlite3.connect(database)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('BEGIN IMMEDIATE')
            try:
                for _ in range(2):
                    with socket.socket() as sock:
                        sock.bind(('127.0.0.1', 0))
                        ports.append(sock.getsockname()[1])
                    processes.append(subprocess.Popen([str(EXE), str(database), f'127.0.0.1:{ports[-1]}'],
                                                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                time.sleep(.5)
                db.commit()
                for port, process in zip(ports, processes):
                    for _ in range(100):
                        self.assertIsNone(process.poll(), 'Concurrent migration failed')
                        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
                        try:
                            connection.request('GET', '/health')
                            response = connection.getresponse()
                            response.read()
                            self.assertEqual(response.status, 200)
                            break
                        except (OSError, http.client.HTTPException):
                            time.sleep(.05)
                        finally:
                            connection.close()
                    else:
                        self.fail('Concurrent server failed to become healthy')
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            finally:
                db.rollback()
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=10)


    def test_account_deletion_purges_personal_data_and_recalculates_scores(self):
        owner, other = self.register('leaving'), self.register('staying')
        second_token = self.call('POST', '/api/auth/login', {'nickname': 'leaving', 'password': 'Strong-pass-123!'})['token']
        run = self.call('POST', '/api/runs', self.run_body('leave-1'), token=owner['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('leave-2', start=1200), token=owner['token'], expected=201)
        remaining = self.call('POST', '/api/runs', self.run_body('stay-1', degrees=.002, seconds=120), token=other['token'], expected=201)
        self.assertEqual(self.call('GET', '/api/rankings?from=0&to=2000')[0]['participants'], 2)
        self.call('DELETE', '/api/me', {'password': 'wrong-password', 'confirmation': 'DELETE'}, token=owner['token'], expected=401)
        self.call('GET', '/api/me', token=owner['token'])
        self.call('DELETE', '/api/me', {'password': 'Strong-pass-123!', 'confirmation': 'DELETE'}, token=owner['token'], expected=204)
        for token in (owner['token'], second_token):
            self.call('GET', '/api/me', token=token, expected=401)
        self.call('POST', '/api/auth/login', {'nickname': 'leaving', 'password': 'Strong-pass-123!'}, expected=401)
        self.call('GET', f"/api/me/runs/{run['id']}", token=other['token'], expected=404)
        row = self.call('GET', '/api/universities/1/stats?from=0&to=2000')
        self.assertEqual((row['participants'], row['runs']), (1, 1))
        self.assertAlmostEqual(row['distance_m'], remaining['distance_m'])
        self.assertAlmostEqual(row['average_distance_m'], remaining['distance_m'])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertIsNone(db.execute('SELECT id FROM members WHERE id=?', (owner['id'],)).fetchone())
            for table in ('sessions', 'runs', 'university_verifications', 'verification_audit'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table} WHERE member_id=?', (owner['id'],)).fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(self.call('GET', '/api/me', token=other['token'])['id'], other['id'])
        fresh = self.register('leaving', verified=False)
        self.assertGreater(fresh['id'], owner['id'])
        self.assertFalse(fresh['university_verified'])
        self.assertEqual(self.call('GET', '/api/me/runs', token=fresh['token']), [])

    def test_deletion_removes_pending_photo_and_review_history(self):
        account = self.register(verified=False)
        first = self.upload(account['token'])
        self.review(first['id'], 'rejected')
        second = self.upload(account['token'])
        self.assertEqual(self.proof_image(second['id'], account['token']), PNG)
        self.call('DELETE', '/api/me', {'password': 'Strong-pass-123!', 'confirmation': 'DELETE'}, token=account['token'], expected=204)
        self.call('GET', '/api/admin/university-verifications?status=pending', token=ADMIN)
        for proof in (first, second):
            self.call('GET', f"/api/admin/university-verifications/{proof['id']}", token=ADMIN, expected=404)
            self.call('GET', f"/api/admin/university-verifications/{proof['id']}/audit", token=ADMIN, expected=404)
            self.proof_image(proof['id'], ADMIN, admin=True, expected=404)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM verification_audit').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM university_verifications').fetchone()[0], 0)

    def test_deletion_failure_rolls_back_every_table(self):
        account = self.register(verified=False)
        first = self.upload(account['token'])
        self.review(first['id'], 'rejected')
        pending = self.upload(account['token'])
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON members BEGIN SELECT RAISE(ABORT,'injected'); END")
            db.commit()
        self.call('DELETE', '/api/me', {'password': 'Strong-pass-123!', 'confirmation': 'DELETE'}, token=account['token'], expected=500)
        self.call('GET', '/api/me', token=account['token'])
        self.assertEqual(self.proof_image(pending['id'], account['token']), PNG)
        self.assertEqual(len(self.call('GET', f"/api/admin/university-verifications/{first['id']}/audit", token=ADMIN)), 1)
        self.assertEqual(len(self.call('GET', '/api/me/runs', token=account['token'])), 1)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            db.execute('DROP TRIGGER fail_delete')
            db.commit()
        self.call('DELETE', '/api/me', {'password': 'Strong-pass-123!', 'confirmation': 'DELETE'}, token=account['token'], expected=204)

    def test_account_change_validation_and_owner_scope(self):
        account, other = self.register(verified=False), self.register('other', verified=False)
        for body in [{}, {'password': 'Strong-pass-123!'}, {'password': 'Strong-pass-123!', 'confirmation': 'yes'},
                     {'password': 'Strong-pass-123!', 'confirmation': 'DELETE', 'member_id': other['id']}]:
            self.call('DELETE', '/api/me', body, token=account['token'], expected=400)
        self.call('DELETE', '/api/me', {'password': 'Strong-pass-123!', 'confirmation': 'DELETE'}, token=ADMIN, expected=401)
        for body in [{}, {'current_password': 'Strong-pass-123!', 'new_password': 'short'},
                     {'current_password': 'Strong-pass-123!', 'new_password': 'Strong-pass-123!'},
                     {'current_password': 'Strong-pass-123!', 'new_password': 'Different-pass-123!', 'member_id': other['id']}]:
            self.call('PATCH', '/api/me/password', body, token=account['token'], expected=400)
        self.call('PATCH', '/api/me/password', {'current_password': 'wrong-password', 'new_password': 'Different-pass-123!'}, token=account['token'], expected=401)
        self.call('GET', '/api/me/password', token=account['token'], expected=405)
        self.call('POST', '/api/auth/logout-all', {'extra': True}, token=account['token'], expected=400)
        for token in (account['token'], other['token']):
            self.call('GET', '/api/me', token=token)

    def test_password_change_rotates_credentials_and_all_sessions(self):
        account, other = self.register(), self.register('other')
        login = self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'})
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            previous_salt = db.execute('SELECT salt FROM members WHERE id=?', (account['id'],)).fetchone()[0]
        next_password = '새로운-비밀번호-123!'
        changed = self.call('PATCH', '/api/me/password', {'current_password': 'Strong-pass-123!', 'new_password': next_password}, token=account['token'])
        self.assertEqual(changed['id'], account['id'])
        self.assertTrue(changed['university_verified'])
        self.assertNotIn(changed['token'], (account['token'], login['token']))
        for token in (account['token'], login['token']):
            self.call('GET', '/api/me', token=token, expected=401)
        self.call('GET', '/api/me', token=changed['token'])
        self.call('GET', '/api/me', token=other['token'])
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'}, expected=401)
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': next_password})
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            salt, digest, iterations = db.execute('SELECT salt,password_hash,iterations FROM members WHERE id=?', (account['id'],)).fetchone()
            self.assertNotEqual(salt, previous_salt)
            self.assertEqual(digest, hashlib.pbkdf2_hmac('sha256', next_password.encode(), salt, iterations))

    def test_password_change_failure_keeps_old_credentials_and_sessions(self):
        account = self.register(verified=False)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TRIGGER fail_new_session BEFORE INSERT ON sessions BEGIN SELECT RAISE(ABORT,'injected'); END")
            db.commit()
        self.call('PATCH', '/api/me/password', {'current_password': 'Strong-pass-123!', 'new_password': 'New-password-123!'}, token=account['token'], expected=500)
        self.call('GET', '/api/me', token=account['token'])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('DROP TRIGGER fail_new_session')
            db.commit()
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'New-password-123!'}, expected=401)
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'})

    def test_logout_all_affects_only_current_member(self):
        account, other = self.register(verified=False), self.register('other', verified=False)
        second = self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'})
        self.call('POST', '/api/auth/logout-all', {}, token=account['token'], expected=204)
        for token in (account['token'], second['token']):
            self.call('GET', '/api/me', token=token, expected=401)
        self.call('GET', '/api/me', token=other['token'])
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'})

    def test_concurrent_password_changes_have_one_winner(self):
        account = self.register(verified=False)
        barrier = threading.Barrier(2)
        def change(index):
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
            body = {'current_password': 'Strong-pass-123!', 'new_password': f'New-password-{index}!'}
            try:
                barrier.wait(timeout=5)
                connection.request('PATCH', '/api/me/password', json.dumps(body), {'Content-Type': 'application/json', 'Authorization': 'Bearer '+account['token']})
                response = connection.getresponse()
                return response.status, json.loads(response.read()), index
            finally:
                connection.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(change, range(2)))
        self.assertEqual(sorted(result[0] for result in results), [200, 401])
        winner = next(result for result in results if result[0] == 200)
        self.call('GET', '/api/me', token=winner[1]['token'])
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': f'New-password-{winner[2]}!'})
        self.call('GET', '/api/me', token=account['token'], expected=401)

    def test_delete_preflight_allows_browser_method(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            connection.request('OPTIONS', '/api/me', headers={'Origin': 'http://localhost:5173', 'Access-Control-Request-Method': 'DELETE',
                                                             'Access-Control-Request-Headers': 'authorization, content-type'})
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 204)
            self.assertIn('DELETE', response.getheader('Access-Control-Allow-Methods'))
            self.assertEqual(response.getheader('Access-Control-Allow-Origin'), 'http://localhost:5173')
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        finally:
            connection.close()
        self.call('OPTIONS', '/api/me', headers={'Origin': 'https://evil.example', 'Access-Control-Request-Method': 'DELETE'}, expected=403)
        # The Android app (Capacitor) is the second configured origin.
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            connection.request('OPTIONS', '/api/me', headers={'Origin': 'https://localhost', 'Access-Control-Request-Method': 'DELETE'})
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 204)
            self.assertEqual(response.getheader('Access-Control-Allow-Origin'), 'https://localhost')
        finally:
            connection.close()
        for origin in ['https://localhost:5173', 'https://local', 'http://localhost', 'http://localhost:5173,https://localhost']:
            self.call('GET', '/api/universities', headers={'Origin': origin}, expected=403)

    def test_account_password_attempts_are_rate_limited(self):
        account = self.register(verified=False)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE auth_limits SET attempts=30')
            db.commit()
        self.call('PATCH', '/api/me/password', {'current_password': 'Strong-pass-123!', 'new_password': 'New-password-123!'}, token=account['token'], expected=429)
        self.call('DELETE', '/api/me', {'password': 'Strong-pass-123!', 'confirmation': 'DELETE'}, token=account['token'], expected=429)
        self.call('GET', '/api/me', token=account['token'])

    def test_weak_new_passwords_are_rejected(self):
        for weak in ['password123', 'PASSWORD123', '12345678', 'abcdefgh', '11111111', 'qwer1234']:
            self.call('POST', '/api/auth/register', {'nickname': 'weakling', 'password': weak, 'university_id': 1}, expected=400)
        account = self.register(verified=False)
        self.call('PATCH', '/api/me/password', {'current_password': 'Strong-pass-123!', 'new_password': 'password1234'},
                  token=account['token'], expected=400)
        self.call('GET', '/api/me', token=account['token'])

    def test_repeated_failed_logins_lock_only_that_account(self):
        self.register(verified=False)
        self.register('otherone', verified=False)
        for _ in range(10):
            self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'wrong-password-1'}, expected=401)
        locked = self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'}, expected=429)
        self.assertEqual(locked['error'], 'account_locked')
        self.call('POST', '/api/auth/login', {'nickname': 'otherone', 'password': 'Strong-pass-123!'})
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE login_failures SET window_at=0')
            db.commit()
        self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'})
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM login_failures WHERE nickname='runner'").fetchone()[0], 0)

    def test_trusted_proxy_header_separates_client_limits(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT OR REPLACE INTO auth_limits(ip,window_at,attempts) VALUES('127.0.0.1',strftime('%s','now'),30)")
            db.commit()
        self.call('POST', '/api/auth/login', {'nickname': 'nobody', 'password': 'Strong-pass-123!'}, expected=429)
        self.call('POST', '/api/auth/login', {'nickname': 'nobody', 'password': 'Strong-pass-123!'},
                  headers={'CF-Connecting-IP': '203.0.113.7'}, expected=401)
        # Malformed proxy values fall back to the socket address.
        self.call('POST', '/api/auth/login', {'nickname': 'nobody', 'password': 'Strong-pass-123!'},
                  headers={'CF-Connecting-IP': '203.0.113.7; DROP'}, expected=429)

    def test_revoked_sessions_cannot_complete_waiting_writes(self):
        account = self.register(verified=False)
        proof = self.upload(account['token'])
        cases = [('PATCH', '/api/me', {'nickname': 'changed'}, None, None),
                 ('POST', '/api/runs', self.run_body(), None, None),
                 ('POST', '/api/me/university-verifications', None, PNG, PROOF_HEADERS),
                 ('POST', f"/api/me/university-verifications/{proof['id']}/cancel", {}, None, None)]
        for method, path, body, raw, headers in cases:
            with self.subTest(path=path):
                token = self.call('POST', '/api/auth/login', {'nickname': 'runner', 'password': 'Strong-pass-123!'})['token']
                with contextlib.closing(sqlite3.connect(self.db)) as db, concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        result = pool.submit(self.call, method, path, body, token, 401, headers, raw)
                        # Reads can authenticate in WAL mode while this write lock
                        # delays the mutation. Revoke the session before releasing it.
                        time.sleep(.2)
                        db.execute('DELETE FROM sessions WHERE member_id=?', (account['id'],))
                        db.commit()
                    finally:
                        db.rollback()
                    result.result(timeout=10)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT nickname FROM members WHERE id=?', (account['id'],)).fetchone()[0], 'runner')
            self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT status,image FROM university_verifications WHERE id=?', (proof['id'],)).fetchone(), ('pending', PNG))


    def test_run_rate_limit_rejects_before_reading_body_and_resets(self):
        account = self.register(verified=False)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('INSERT INTO run_request_limits VALUES(?,?,60)', (account['id'], int(time.time())//60))
            db.commit()
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            conn.putrequest('POST', '/api/runs')
            conn.putheader('Authorization', 'Bearer '+account['token'])
            conn.putheader('Content-Type', 'application/json')
            conn.putheader('Content-Length', '1000000')
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(response.status, 429)
            self.assertTrue(1 <= int(response.getheader('Retry-After')) <= 60)
            self.assertIn('Retry-After', response.getheader('Access-Control-Expose-Headers'))
            self.assertEqual(json.loads(response.read())['error'], 'run_upload_rate_limited')
        finally:
            conn.close()
        self.call('GET', '/api/me', token=account['token'])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE run_request_limits SET window_at=window_at-2'); db.commit()
        self.call('POST', '/api/runs', {}, token=account['token'], expected=400)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT attempts FROM run_request_limits').fetchone()[0], 1)
        other = self.register('other', verified=False)
        self.call('POST', '/api/runs', self.run_body(), token=other['token'], expected=201)

    def test_run_daily_quota_preserves_idempotent_retries(self):
        account = self.register(verified=False)
        first = self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE run_daily_usage SET uploads=100 WHERE member_id=?', (account['id'],)); db.commit()
        retry = self.call('POST', '/api/runs', self.run_body(), token=account['token'])
        self.assertEqual(retry['id'], first['id'])
        result = self.call('POST', '/api/runs', self.run_body('second', 2000), token=account['token'], expected=429)
        self.assertEqual(result['error'], 'run_daily_quota')
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT uploads FROM run_daily_usage').fetchone()[0], 100)
            self.assertEqual(db.execute('SELECT total_runs FROM run_storage_usage').fetchone()[0], 1)
            db.execute('UPDATE run_daily_usage SET day_kst=day_kst-1'); db.commit()
        self.call('POST', '/api/runs', self.run_body('second', 2000), token=account['token'], expected=201)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT uploads FROM run_daily_usage').fetchone()[0], 1)

    def test_run_daily_bytes_and_total_storage_quota(self):
        account = self.register(verified=False)
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE run_daily_usage SET gps_bytes=?', (50*1024*1024,)); db.commit()
        result = self.call('POST', '/api/runs', self.run_body('second', 2000), token=account['token'], expected=429)
        self.assertEqual(result['error'], 'run_daily_quota')
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE run_daily_usage SET gps_bytes=0')
            db.execute('UPDATE run_storage_usage SET total_bytes=?', (256*1024*1024,)); db.commit()
        result = self.call('POST', '/api/runs', self.run_body('second', 2000), token=account['token'], expected=409)
        self.assertEqual(result['error'], 'run_storage_quota')
        self.call('POST', '/api/runs', self.run_body(), token=account['token'])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0], 1)
        other = self.register('other', verified=False)
        self.call('POST', '/api/runs', self.run_body(), token=other['token'], expected=201)

    def test_concurrent_uploads_cannot_exceed_daily_quota(self):
        account = self.register(verified=False)
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE run_daily_usage SET uploads=99'); db.commit()
        def submit(index):
            conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
            try:
                conn.request('POST', '/api/runs', json.dumps(self.run_body('race-'+str(index), 2000+index*1000)),
                    {'Authorization': 'Bearer '+account['token'], 'Content-Type':'application/json'})
                response = conn.getresponse(); response.read(); return response.status
            finally:
                conn.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, range(2)))
        self.assertEqual(sorted(results), [201, 429])
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT uploads FROM run_daily_usage').fetchone()[0], 100)
            self.assertEqual(db.execute('SELECT total_runs FROM run_storage_usage').fetchone()[0], 2)

    def test_failed_run_insert_rolls_back_storage_counters(self):
        account = self.register(verified=False)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TRIGGER fail_run AFTER INSERT ON runs BEGIN SELECT RAISE(ABORT,'injected'); END"); db.commit()
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=500)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            for table in ('runs','run_storage_usage','run_daily_usage'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
            db.execute('DROP TRIGGER fail_run'); db.commit()
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        self.call('DELETE', '/api/me', {'password':'Strong-pass-123!', 'confirmation':'DELETE'}, token=account['token'], expected=204)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            for table in ('run_request_limits','run_storage_usage','run_daily_usage'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0], 0)

    def test_v2_upgrade_backfills_usage_and_preserves_records(self):
        account = self.register(verified=False)
        self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        self.stop()
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            size = db.execute('SELECT length(CAST(gps_json AS BLOB)) FROM runs').fetchone()[0]
            db.execute('DROP TRIGGER runs_usage_insert'); db.execute('DROP TRIGGER runs_usage_delete')
            for table in ('run_request_limits','run_storage_usage','run_daily_usage'):
                db.execute('DROP TABLE '+table)
            db.execute('PRAGMA user_version=2'); db.commit()
        self.start()
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT total_runs,total_bytes FROM run_storage_usage').fetchone(), (1,size))
            self.assertEqual(db.execute('SELECT uploads,gps_bytes FROM run_daily_usage').fetchone(), (1,size))
        self.call('POST', '/api/runs', self.run_body(), token=account['token'])
        self.call('POST', '/api/runs', self.run_body('second',2000), token=account['token'], expected=201)
        self.stop(); self.start()
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT total_runs FROM run_storage_usage').fetchone()[0], 2)

    def test_server_stats_include_all_records_beyond_old_frontend_cap(self):
        account = self.register(verified=False)
        first = self.call('POST', '/api/runs', self.run_body(), token=account['token'], expected=201)
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<10002) "
                "INSERT INTO runs(member_id,university_id,client_key,fingerprint,started_at,ended_at,distance_mm,"
                "max_segment_mps,max_window_mps,average_mps,flags,gps_json,created_at) "
                "SELECT member_id,university_id,'bulk-'||x,CAST('bulk-'||x AS BLOB),started_at+x*100,ended_at+x*100,"
                "distance_mm,max_segment_mps,max_window_mps,average_mps,flags,gps_json,created_at FROM runs,n WHERE id=?", (first['id'],))
            db.commit()
        stats = self.call('GET', '/api/me/stats?from=0&to=4102444800', token=account['token'])
        self.assertEqual(stats['accepted_runs'],10003)
        self.assertAlmostEqual(stats['distance_m'],first['distance_m']*10003,places=3)
        self.assertEqual(stats['duration_seconds'],60*10003)
        self.assertAlmostEqual(stats['pace_seconds_per_km'],60*1000/first['distance_m'])
        self.assertEqual(len(self.call('GET','/api/me/runs?limit=200&offset=10000',token=account['token'])),3)

    def test_stats_series_buckets_match_period_stats(self):
        DAY, WEEK = 86400, 7 * 86400
        start = 1_700_000_000
        me, other = self.register('me', verified=False), self.register('other', verified=False)
        normal = self.call('POST', '/api/runs', self.run_body('d0-a', start + 100), token=me['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('d0-b', start + 1000), token=me['token'], expected=201)
        flagged = self.call('POST', '/api/runs', self.run_body('d2-fast', start + 2 * DAY, degrees=.01), token=me['token'], expected=201)
        self.assertFalse(flagged['accepted'])
        # Outside [from,to) or owned by someone else: never counted.
        self.call('POST', '/api/runs', self.run_body('before', start - 100), token=me['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('at-to', start + 3 * DAY), token=me['token'], expected=201)
        self.call('POST', '/api/runs', self.run_body('other', start + 100), token=other['token'], expected=201)

        days = self.call('GET', f'/api/me/stats/series?from={start}&to={start + 3 * DAY}&bucket=day', token=me['token'])
        self.assertEqual([(d['from'], d['to']) for d in days], [(start + i * DAY, start + (i + 1) * DAY) for i in range(3)])
        self.assertEqual(days[0]['accepted_runs'], 2)
        self.assertAlmostEqual(days[0]['distance_m'], normal['distance_m'] * 2, places=3)
        self.assertEqual(days[0]['duration_seconds'], 120)
        self.assertEqual(days[1], {'from': start + DAY, 'to': start + 2 * DAY, 'distance_m': 0, 'accepted_runs': 0,
                                   'flagged_runs': 0, 'duration_seconds': 0, 'pace_seconds_per_km': None})
        self.assertEqual((days[2]['accepted_runs'], days[2]['flagged_runs'], days[2]['distance_m']), (0, 1, 0))
        self.assertIsNone(days[2]['pace_seconds_per_km'])
        for bucket in days:  # Same numbers as asking /api/me/stats once per bucket.
            single = self.call('GET', f"/api/me/stats?from={bucket['from']}&to={bucket['to']}", token=me['token'])
            self.assertEqual({k: v for k, v in bucket.items() if k not in ('from', 'to')}, single)

        weeks = self.call('GET', f'/api/me/stats/series?from={start}&to={start + 2 * WEEK}&bucket=week', token=me['token'])
        self.assertEqual(len(weeks), 2)
        self.assertEqual((weeks[0]['accepted_runs'], weeks[0]['flagged_runs']), (3, 1))  # includes 'at-to'
        self.assertEqual(weeks[1]['accepted_runs'], 0)

        base = f'/api/me/stats/series?from={start}'
        for path, error in [(f'{base}&to={start + DAY}', 'invalid_bucket'),
                            (f'{base}&to={start + DAY}&bucket=month', 'invalid_bucket'),
                            (f'{base}&to={start + DAY + 1}&bucket=day', 'invalid_period'),
                            (f'{base}&to={start + 367 * DAY}&bucket=day', 'invalid_period'),
                            (f'/api/me/stats/series?from={start}&to={start}&bucket=day', 'invalid_period')]:
            self.assertEqual(self.call('GET', path, token=me['token'], expected=400), {'error': error})
        self.assertEqual(len(self.call('GET', f'{base}&to={start + 366 * DAY}&bucket=day', token=me['token'])), 366)
        self.call('GET', f'{base}&to={start + DAY}&bucket=day&bucket=day', token=me['token'], expected=400)
        self.call('GET', f'{base}&to={start + DAY}&bucket=day', expected=401)
        self.call('POST', f'{base}&to={start + DAY}&bucket=day', {}, token=me['token'], expected=405)


if __name__ == '__main__':
    unittest.main()
