# Pol Alcoverro
# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# Copyright (c) 2021-present Kaleidos INC

import importlib
from types import SimpleNamespace

import pytest

from django.contrib.auth import get_user_model

from taiga.base import exceptions as exc

from tests import factories as f


class DummyRequest(SimpleNamespace):
    def __init__(self, data):
        super().__init__(DATA=data)


@pytest.fixture
def reload_google(settings):
    from taiga.auth import services as auth_services

    original_plugins = dict(auth_services.auth_plugins)

    def _reload(extra_settings=None):
        config = {
            "CLIENT_IDS": ["test-client"],
            "ALLOWED_DOMAINS": ["upc.edu", "estudiantat.upc.edu"],
            "AUTO_CREATE_USERS": True,
            "ENABLED": True,
        }
        if extra_settings:
            config.update(extra_settings)
        settings.GOOGLE_AUTH = config

        import taiga.auth.providers.google as google_module

        module = importlib.reload(google_module)
        return module

    yield _reload

    auth_services.auth_plugins.clear()
    auth_services.auth_plugins.update(original_plugins)


@pytest.mark.django_db
def test_login_creates_new_user(monkeypatch, reload_google):
    google_module = reload_google()

    captured_user = {}

    def fake_verify(raw_token, request, audience):
        assert raw_token == "good-token"
        assert audience == "test-client"
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "john@upc.edu",
            "email_verified": True,
            "name": "John Doe",
        }

    def fake_auth_response(user):
        captured_user["instance"] = user
        return {"auth_token": "dummy", "refresh": "dummy"}

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)
    monkeypatch.setattr(google_module, "make_auth_response_data", fake_auth_response)

    request = DummyRequest({"credential": "good-token", "client_id": "test-client"})

    response = google_module.login_with_google(request)

    user_model = get_user_model()
    user = user_model.objects.get(email="john@upc.edu")

    assert response == {"auth_token": "dummy", "refresh": "dummy"}
    assert captured_user["instance"] == user
    assert user.full_name == "John Doe"
    assert user.verified_email is True
    assert user.has_usable_password() is False


@pytest.mark.django_db
def test_login_updates_existing_user(monkeypatch, reload_google):
    google_module = reload_google()

    user = f.UserFactory(
        username="existing",
        email="existing@upc.edu",
        verified_email=False,
        full_name="",
        is_system=False,
    )

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "https://accounts.google.com",
            "email": "existing@upc.edu",
            "email_verified": True,
            "name": "Existing User",
        }

    def fake_auth_response(auth_user):
        assert auth_user == user
        return {"auth_token": "dummy", "refresh": "dummy"}

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)
    monkeypatch.setattr(google_module, "make_auth_response_data", fake_auth_response)

    request = DummyRequest({"credential": "valid", "client_id": "test-client"})

    result = google_module.login_with_google(request)

    user.refresh_from_db()
    assert result["auth_token"] == "dummy"
    assert user.verified_email is True
    assert user.full_name == "Existing User"


@pytest.mark.django_db
def test_login_rejects_disallowed_domain(monkeypatch, reload_google):
    google_module = reload_google()

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "intruder@gmail.com",
            "email_verified": True,
        }

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)

    request = DummyRequest({"credential": "token", "client_id": "test-client"})

    with pytest.raises(exc.BadRequest) as error_info:
        google_module.login_with_google(request)

    assert "not allowed" in str(error_info.value.detail)


@pytest.mark.django_db
def test_login_rejects_when_auto_create_disabled(monkeypatch, reload_google):
    google_module = reload_google({"AUTO_CREATE_USERS": False})
    assert google_module.AUTO_CREATE_USERS is False

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "new@upc.edu",
            "email_verified": True,
        }

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)

    request = DummyRequest({"credential": "token", "client_id": "test-client"})

    with pytest.raises(exc.BadRequest) as error_info:
        google_module.login_with_google(request)

    assert "not associated" in str(error_info.value.detail)


@pytest.mark.django_db
def test_login_generates_unique_username(monkeypatch, reload_google):
    google_module = reload_google()

    f.UserFactory(username="john", email="john@example.com")

    created_users = {}

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "john@upc.edu",
            "email_verified": True,
            "given_name": "John",
            "family_name": "Smith",
        }

    def fake_auth_response(user):
        created_users["instance"] = user
        return {"auth_token": "dummy", "refresh": "dummy"}

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)
    monkeypatch.setattr(google_module, "make_auth_response_data", fake_auth_response)

    request = DummyRequest({"credential": "token", "client_id": "test-client"})

    google_module.login_with_google(request)

    user_model = get_user_model()
    user = user_model.objects.get(email="john@upc.edu")
    assert created_users["instance"].username == "john-1"
    assert user.username == "john-1"


@pytest.mark.django_db
def test_login_rejects_unexpected_audience(monkeypatch, reload_google):
    google_module = reload_google()

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "other-client",
            "iss": "accounts.google.com",
            "email": "john@upc.edu",
            "email_verified": True,
        }

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)

    request = DummyRequest({"credential": "token", "client_id": "test-client"})

    with pytest.raises(exc.BadRequest) as error_info:
        google_module.login_with_google(request)

    assert "Invalid Google credential" in str(error_info.value.detail)


@pytest.mark.django_db
def test_login_auto_accepts_pending_invitations_for_new_user(monkeypatch, reload_google):
    from taiga.projects.models import Membership
    from taiga.projects.notifications.models import NotifyPolicy

    google_module = reload_google()

    project_a = f.ProjectFactory()
    role_a = f.RoleFactory(project=project_a, name="Developer")
    inv_a = f.InvitationFactory(
        project=project_a,
        role=role_a,
        email="student.name@estudiantat.upc.edu",
    )

    project_b = f.ProjectFactory()
    role_b = f.RoleFactory(project=project_b, name="Scrum Master")
    inv_b = f.InvitationFactory(
        project=project_b,
        role=role_b,
        email="Student.Name@Estudiantat.UPC.edu",
    )

    other_inv = f.InvitationFactory(
        project=project_a,
        role=role_a,
        email="other.student@estudiantat.upc.edu",
    )

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "student.name@estudiantat.upc.edu",
            "email_verified": True,
            "name": "Student Name",
        }

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)
    monkeypatch.setattr(
        google_module,
        "make_auth_response_data",
        lambda user: {"id": user.id, "auth_token": "dummy"},
    )

    request = DummyRequest({"credential": "token", "client_id": "test-client"})
    google_module.login_with_google(request)

    user = get_user_model().objects.get(email="student.name@estudiantat.upc.edu")

    inv_a.refresh_from_db()
    inv_b.refresh_from_db()
    other_inv.refresh_from_db()

    assert inv_a.user == user
    assert inv_a.role == role_a
    assert inv_b.user == user
    assert inv_b.role == role_b
    assert other_inv.user is None
    assert Membership.objects.filter(user=user).count() == 2
    assert NotifyPolicy.objects.filter(project=project_a, user=user).exists()
    assert NotifyPolicy.objects.filter(project=project_b, user=user).exists()


@pytest.mark.django_db
def test_login_cleans_up_duplicate_pending_invitations(monkeypatch, reload_google):
    from taiga.projects.models import Membership

    google_module = reload_google()

    project = f.ProjectFactory()
    role = f.RoleFactory(project=project, name="Developer")
    existing_user = f.UserFactory(email="dup@estudiantat.upc.edu", is_system=False)
    existing_membership = f.MembershipFactory(project=project, role=role, user=existing_user)
    stale_invitation = f.InvitationFactory(
        project=project,
        role=role,
        email="DUP@estudiantat.upc.edu",
    )

    other_project = f.ProjectFactory()
    other_role = f.RoleFactory(project=other_project, name="Developer")
    dup_inv_1 = f.InvitationFactory(
        project=other_project,
        role=other_role,
        email="dup@estudiantat.upc.edu",
    )
    dup_inv_2 = f.InvitationFactory(
        project=other_project,
        role=other_role,
        email="Dup@estudiantat.upc.edu",
    )

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "dup@estudiantat.upc.edu",
            "email_verified": True,
            "name": "Dup Student",
        }

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)
    monkeypatch.setattr(
        google_module,
        "make_auth_response_data",
        lambda user: {"id": user.id, "auth_token": "dummy"},
    )

    request = DummyRequest({"credential": "token", "client_id": "test-client"})
    google_module.login_with_google(request)

    assert Membership.objects.filter(pk=existing_membership.pk, user=existing_user).exists()
    assert not Membership.objects.filter(pk=stale_invitation.pk).exists()
    assert Membership.objects.filter(project=other_project, user=existing_user).count() == 1
    assert Membership.objects.filter(project=other_project, user__isnull=True).count() == 0
    assert Membership.objects.filter(pk=dup_inv_1.pk, user=existing_user).exists()
    assert not Membership.objects.filter(pk=dup_inv_2.pk).exists()


@pytest.mark.django_db
def test_login_auto_accept_remains_compatible_with_invitation_token(monkeypatch, reload_google):
    from taiga.projects.services.invitations import accept_invitation_by_existing_user

    google_module = reload_google()

    project = f.ProjectFactory()
    role = f.RoleFactory(project=project, name="Developer")
    invitation = f.InvitationFactory(
        project=project,
        role=role,
        email="token.student@estudiantat.upc.edu",
    )

    def fake_verify(raw_token, request, audience):
        return {
            "aud": "test-client",
            "iss": "accounts.google.com",
            "email": "token.student@estudiantat.upc.edu",
            "email_verified": True,
            "name": "Token Student",
        }

    monkeypatch.setattr(google_module.id_token, "verify_oauth2_token", fake_verify)
    monkeypatch.setattr(
        google_module,
        "make_auth_response_data",
        lambda user: {"id": user.id, "auth_token": "dummy"},
    )

    request = DummyRequest({
        "credential": "token",
        "client_id": "test-client",
        "invitation_token": invitation.token,
    })
    data = google_module.login_with_google(request)

    # Mirrors AuthViewSet.create() calling accept_invitation_by_existing_user after login_func
    user = accept_invitation_by_existing_user(invitation.token, data["id"])

    invitation.refresh_from_db()
    assert invitation.user == user
