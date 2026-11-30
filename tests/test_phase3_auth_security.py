"""Hardware-free behavioral regression tests for Phase 3 auth policy.

Extract auth implementation without creating a real MongoDB client on import.
Real MongoDB atomicity, OAuth browser flow and Qt event handling need integration tests.
"""
import ast
import base64
import hashlib
import hmac
import os
import re
import secrets
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
from app_core.rbac import ADMIN, OPERATOR, ROLES, normalize_role

ROOT = Path(__file__).resolve().parents[1]


def auth_module():
    tree = ast.parse((ROOT / 'db.py').read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in ('Database', 'hash_secret', 'verify_secret')]
    users = mock.Mock()
    mongo = NS(db={'users': users}, require_available=mock.Mock())
    ns = dict(mongo=mongo, ADMIN=ADMIN, OPERATOR=OPERATOR, ROLES=ROLES, normalize_role=normalize_role,
              os=os, re=re, secrets=secrets, hashlib=hashlib, hmac=hmac, base64=base64,
              datetime=datetime, timedelta=timedelta, _PASSWORD_ITERATIONS=600_000,
              get_config=lambda: NS(max_login_attempts=5, lockout_minutes=15))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'db.py', 'exec'), ns)
    return ns, users


class AuthSecurityTests(unittest.TestCase):
    def setUp(self):
        self.ns, self.users = auth_module()
        self.admin = {'_id': 1, 'username': 'admin', 'role': ADMIN, 'active': True}
        self.operator = {'_id': 2, 'username': 'operator', 'role': OPERATOR, 'active': True}
        self.db = self.ns['Database'](actor=self.admin)
        self.users.find_one.return_value = self.admin.copy()
        self.users.update_one.return_value = NS(matched_count=1)
        self.ns['hash_secret'] = mock.Mock(return_value='new-hash')
        self.ns['verify_secret'] = mock.Mock(return_value=(True, False))

    def test_anonymous_cannot_manage_accounts(self):
        db = self.ns['Database']()
        for name, args in [('list_users', ()), ('create_managed_user', ('new','password')), ('set_user_role', ('x',ADMIN)), ('set_user_active', ('x',False)), ('admin_reset_password', ('x','password')), ('clear_user_lockout', ('x',)), ('link_provider_identity', ('x','google','sub'))]:
            with self.subTest(name=name), self.assertRaises(PermissionError):
                getattr(db,name)(*args)
        self.users.update_one.assert_not_called()
        self.users.insert_one.assert_not_called()

    def test_operator_cannot_elevate_role(self):
        self.users.find_one.return_value = self.operator.copy()
        db = self.ns['Database'](actor=self.operator)
        with self.assertRaises(PermissionError): db.set_user_role('operator', ADMIN)
        self.users.update_one.assert_not_called()

    def test_disabled_admin_revokes_access(self):
        self.users.find_one.return_value = dict(self.admin, active=False)
        with self.assertRaises(PermissionError): self.db.list_users()
        self.users.find.assert_not_called()

    def test_admin_demotion_revokes_access(self):
        self.users.find_one.return_value = dict(self.admin, role=OPERATOR)
        with self.assertRaises(PermissionError): self.db.admin_reset_password('operator','password')

    def test_revision_change_revokes_legacy_session(self):
        self.users.find_one.return_value = dict(self.admin, security_revision=1)
        with self.assertRaises(PermissionError): self.db.validate_session(self.admin)

    def test_legacy_active_admin_remains_compatible(self):
        self.assertEqual(self.db.validate_session(self.admin,admin=True), self.admin)

    def test_db_unavailable_denies_administration(self):
        self.ns['mongo'].require_available.side_effect = OSError('offline')
        with self.assertRaises(OSError): self.db.list_users()
        self.users.find.assert_not_called()

    def test_role_change_increments_revision(self):
        self.db.set_user_role('operator', ADMIN)
        self.assertEqual(self.users.update_one.call_args.args[1]['$inc'],{'security_revision':1})

    def test_password_reset_increments_revision_and_clears_lock(self):
        self.db.admin_reset_password('operator','new-password')
        update = self.users.update_one.call_args.args[1]
        self.assertEqual(update['$inc'],{'security_revision':1})
        self.assertIn('locked_until',update['$unset'])
        self.assertEqual(update['$set']['failed_login_count'],0)

    def test_disable_increments_revision(self):
        self.db.set_user_active('operator', False)
        self.assertEqual(self.users.update_one.call_args.args[1]['$inc'],{'security_revision':1})

    def test_security_questions_cannot_reset_password(self):
        self.assertIsNone(self.db.get_security_question('admin'))
        self.assertFalse(self.db.verify_security_answer('admin','answer'))
        with self.assertRaises(PermissionError): self.db.update_password('admin','password')
        self.users.update_one.assert_not_called()

    def test_self_enrollment_disabled_by_default(self):
        with mock.patch.dict(os.environ, {'EYRES_ALLOW_SELF_ENROLLMENT':'0'}):
            with self.assertRaises(PermissionError): self.db.create_user('x','password','','q','a')
        self.users.insert_one.assert_not_called()

    def test_google_enrollment_disabled_by_default(self):
        self.users.find_one.return_value = None
        with mock.patch.dict(os.environ, {'EYRES_ALLOW_SELF_ENROLLMENT':'0'}):
            with self.assertRaises(PermissionError): self.db.create_google_user('x@example.com','X','sub')
        self.users.insert_one.assert_not_called()

    def test_existing_google_identity_remains_usable(self):
        existing = dict(self.operator, auth_provider='google',provider_user_id='sub')
        self.users.find_one.return_value = existing
        with mock.patch.dict(os.environ, {'EYRES_ALLOW_SELF_ENROLLMENT':'0'}):
            self.assertEqual(self.db.create_google_user('x@example.com','X','sub'),existing)
        self.users.insert_one.assert_not_called()

    def test_new_google_cannot_claim_existing_email_even_with_opt_in(self):
        self.users.find_one.side_effect = [None,self.operator]
        with mock.patch.dict(os.environ, {'EYRES_ALLOW_SELF_ENROLLMENT':'1'}):
            with self.assertRaises(PermissionError): self.db.create_google_user('x@example.com','X','sub')
        self.users.insert_one.assert_not_called()

    def test_concurrent_disable_prevents_stale_success(self):
        self.users.find_one.side_effect = [dict(self.admin,password='old'),dict(self.admin,active=False)]
        self.users.update_one.return_value = NS(matched_count=0)
        self.assertIsNone(self.db.find_user('admin','pw'))
        self.assertEqual(self.users.update_one.call_args.args[0]['password'],'old')

    def test_failed_attempt_cas_retries_using_new_counter(self):
        self.ns['verify_secret'].return_value = (False,False)
        self.users.find_one.side_effect = [dict(self.operator,password='old',failed_login_count=2),dict(self.operator,password='old',failed_login_count=4)]
        self.users.update_one.side_effect = [NS(matched_count=0),NS(matched_count=1)]
        self.assertIsNone(self.db.find_user('operator','bad'))
        condition, update = self.users.update_one.call_args.args
        self.assertEqual(condition['failed_login_count'],4)
        self.assertEqual(update['$set']['failed_login_count'],5)
        self.assertIn('locked_until',update['$set'])

    def test_locked_account_cannot_log_in(self):
        self.users.find_one.return_value = dict(self.operator,locked_until=datetime.utcnow()+timedelta(minutes=1))
        self.assertIsNone(self.db.find_user('operator','pw'))
        self.ns['verify_secret'].assert_not_called()

    def test_legacy_password_upgrade_uses_conditional_write(self):
        self.ns['verify_secret'].return_value = (True,True)
        self.users.find_one.return_value = dict(self.operator,password='legacy')
        self.assertIsNotNone(self.db.find_user('operator','pw'))
        condition, update = self.users.update_one.call_args.args
        self.assertEqual(condition['password'],'legacy')
        self.assertEqual(update['$set']['password'],'new-hash')

    def test_google_identity_cannot_be_replaced_silently(self):
        self.users.find_one.side_effect = [self.admin,dict(self.operator,auth_provider='google',provider_user_id='old')]
        with self.assertRaises(PermissionError): self.db.link_provider_identity('operator','google','new')
        self.users.update_one.assert_not_called()


if __name__ == '__main__': unittest.main()
