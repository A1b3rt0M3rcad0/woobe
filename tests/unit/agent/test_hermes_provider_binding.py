from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from modules.agent.domain.enums import CredentialStatus, Provider
from modules.agent.domain.errors import CredentialNotFoundError
from modules.agent.domain.model_spec import ModelSpec, model_spec_hash
from modules.agent.application.interfaces.execution_context import (
    current_execution,
    new_execution_context,
)
from modules.agent.infra.execution.ask_use_case import AskAgentUseCase
from shared.contracts.errors import ValidationError


class _CredentialRepository:
    def __init__(self, credential):
        self.credential = credential

    async def get_by_id(self, credential_id):
        if self.credential.id == credential_id:
            return self.credential
        return None


def _agent(*, project_id, credential_id, provider="openai"):
    return SimpleNamespace(
        id=uuid4(),
        project_id=project_id,
        provider_credential_id=credential_id,
        provider=provider,
        model="fixture-model",
        settings={},
    )


def _credential(*, project_id, provider="openai", status=CredentialStatus.active):
    return SimpleNamespace(
        id=uuid4(),
        project_id=project_id,
        provider=provider,
        status=status,
        encrypted_secret="never-read-in-this-test",
        authentication=None,
    )


def _fallback_spec(*, provider="openai", model_id="fixture-fallback"):
    return ModelSpec.from_dict(
        {
            "provider": provider,
            "model_id": model_id,
            "display_name": "Fallback fixture",
            "model_type": "language",
            "operations": ["language.generate"],
            "input_modalities": ["text"],
            "output_modalities": ["text"],
            "interaction": {"mode": "chat", "supports_conversation": True},
        }
    )


def _fallback_agent(*, project_id, credential_id, provider="openai"):
    spec = _fallback_spec(provider=provider)
    return SimpleNamespace(
        project_id=project_id,
        fallback_provider=provider,
        fallback_model=spec.model_id,
        fallback_credential_id=credential_id,
        settings={
            "fallback_model_spec": spec.as_dict(),
            "fallback_model_spec_hash": model_spec_hash(spec),
        },
    )


@pytest.mark.asyncio
async def test_provider_credential_from_another_project_is_not_resolved():
    project_id = uuid4()
    credential = _credential(project_id=uuid4())
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    with pytest.raises(CredentialNotFoundError):
        await use_case._load_credential(
            _CredentialRepository(credential),
            _agent(project_id=project_id, credential_id=credential.id),
        )


@pytest.mark.asyncio
async def test_revoked_provider_credential_is_denied_before_secret_resolution():
    project_id = uuid4()
    credential = _credential(
        project_id=project_id,
        status=CredentialStatus.revoked,
    )
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    with pytest.raises(ValidationError, match="credential is not active"):
        await use_case._load_credential(
            _CredentialRepository(credential),
            _agent(project_id=project_id, credential_id=credential.id),
        )


@pytest.mark.asyncio
async def test_provider_credential_must_match_agent_provider():
    project_id = uuid4()
    credential = _credential(project_id=project_id, provider=Provider.openrouter)
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    with pytest.raises(ValidationError, match="does not match Agent provider"):
        await use_case._load_credential(
            _CredentialRepository(credential),
            _agent(project_id=project_id, credential_id=credential.id),
        )


@pytest.mark.asyncio
async def test_legacy_custom_provider_alias_matches_openai_compatible_credential():
    project_id = uuid4()
    credential = _credential(project_id=project_id, provider=Provider.openai_compatible)
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    resolved = await use_case._load_credential(
        _CredentialRepository(credential),
        _agent(
            project_id=project_id,
            credential_id=credential.id,
            provider=Provider.custom,
        ),
    )

    assert resolved is credential


def test_fallback_binding_rejects_credential_from_another_project():
    project_id = uuid4()
    credential = _credential(project_id=uuid4())
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    with pytest.raises(CredentialNotFoundError):
        use_case._require_fallback_credential_binding(
            _fallback_agent(project_id=project_id, credential_id=credential.id),
            credential,
        )


@pytest.mark.parametrize(
    ("status", "credential_provider", "expected_error"),
    [
        (CredentialStatus.revoked, "openai", "not active"),
        (CredentialStatus.active, "openrouter", "does not match Agent provider"),
    ],
)
def test_fallback_binding_rejects_revoked_or_mismatched_credential(
    status, credential_provider, expected_error
):
    project_id = uuid4()
    credential = _credential(
        project_id=project_id,
        provider=credential_provider,
        status=status,
    )
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    with pytest.raises(ValidationError, match=expected_error):
        use_case._require_fallback_credential_binding(
            _fallback_agent(project_id=project_id, credential_id=credential.id),
            credential,
        )


@pytest.mark.parametrize(
    "tamper",
    [
        {"fallback_model": "different-model"},
        {"fallback_provider": "openrouter"},
        {"fallback_model_spec_hash": "0" * 64},
    ],
)
def test_fallback_binding_rejects_model_spec_drift(tamper):
    project_id = uuid4()
    credential = _credential(project_id=project_id)
    agent = _fallback_agent(project_id=project_id, credential_id=credential.id)
    for key, value in tamper.items():
        if key == "fallback_model_spec_hash":
            agent.settings[key] = value
        else:
            setattr(agent, key, value)
    use_case = AskAgentUseCase(transactions=object(), encryption_key="fixture-encryption-key")

    with pytest.raises(ValidationError):
        use_case._require_fallback_credential_binding(agent, credential)


def test_standard_fallback_factory_requires_woobe_prepared_credential_binding():
    from modules.agent.infra.execution.capabilities.preparation import (
        _prepare_fallback_model_factory,
    )

    credential_id = uuid4()
    spec = _fallback_spec()
    agent = SimpleNamespace(
        provider="openai",
        model="primary-model",
        max_output_tokens=100,
        temperature=0.2,
        fallback_provider="openai",
        fallback_model=spec.model_id,
        fallback_credential_id=credential_id,
        fallback_provider_model_id=uuid4(),
        settings={
            "fallback_model_spec": spec.as_dict(),
            "fallback_model_spec_hash": model_spec_hash(spec),
        },
    )

    class _Factory:
        calls = 0

        def create_chat_model(self, **_kwargs):
            self.calls += 1
            return object()

    factory = _Factory()
    request = SimpleNamespace(
        agent=agent,
        llm_factory=factory,
        json_enabled=False,
    )
    build_fallback = _prepare_fallback_model_factory(
        request,
        primary_provider="openai",
        streaming_enabled=False,
    )
    assert build_fallback is not None
    context = new_execution_context()
    context.prepared_fallback = {
        "api_key": "",
        "base_url": "http://127.0.0.1:43121/v1",
        "credential_id": str(credential_id),
        "provider": "openai",
        "model": spec.model_id,
        "model_spec_hash": model_spec_hash(spec),
    }
    token = current_execution.set(context)
    try:
        with pytest.raises(ValueError, match="Prepared fallback credential"):
            build_fallback()
    finally:
        current_execution.reset(token)

    assert factory.calls == 0
