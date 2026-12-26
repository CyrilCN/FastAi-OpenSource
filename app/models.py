from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator

NAME_RE = re.compile(r"^[\w\u4e00-\u9fff ._\-()（）]+$", re.UNICODE)


class InstanceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    customer_name: str = Field(..., min_length=1, max_length=80)
    customer_contact: str = Field("", max_length=200)
    image: str = Field("", max_length=300)
    gpu_ids: list[int] = Field(default_factory=list)
    cpu_cores: float = Field(..., gt=0)
    memory_gb: int = Field(..., gt=0)
    disk_gb: int = Field(..., ge=1)
    shm_gb: int | None = Field(None, ge=1)
    ssh_port: int | None = Field(None, ge=1, le=65535)
    jupyter_port: int | None = Field(None, ge=1, le=65535)
    password: str | None = Field(None, min_length=6, max_length=128)
    notes: str = Field("", max_length=5000)
    price_monthly: float | None = Field(None, ge=0)
    expires_at: str | None = Field(None, max_length=40)
    authorized_keys: str = Field("", max_length=10000)
    extra_env: dict[str, str] = Field(default_factory=dict)
    command: list[str] | None = None
    entrypoint: list[str] | None = None
    # Optional soft-deleted instance whose retained workspace should be reused
    # directly (no copy). The backend validates that it is not active/claimed.
    reuse_instance_id: str | None = Field(None, max_length=64)
    restore_backup_id: str | None = Field(None, max_length=64)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("实例名称不能为空")
        if not NAME_RE.match(value):
            raise ValueError("实例名称只能包含中英文、数字、空格和 ._-()")
        return value

    @field_validator("gpu_ids")
    @classmethod
    def validate_gpu_ids(cls, value: list[int]) -> list[int]:
        cleaned = [int(item) for item in value]
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("GPU 不能重复选择")
        if any(item < 0 or item > 31 for item in cleaned):
            raise ValueError("GPU 编号不合法")
        return sorted(cleaned)

    @field_validator("customer_name")
    @classmethod
    def validate_customer(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("客户名称不能为空")
        return value

    @field_validator("extra_env")
    @classmethod
    def validate_env(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 50:
            raise ValueError("环境变量过多")
        for key, val in value.items():
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key or ""):
                raise ValueError(f"环境变量名不合法: {key}")
            if len(str(val)) > 4096:
                raise ValueError(f"环境变量 {key} 过长")
        return {str(key): str(val) for key, val in value.items()}


class InstanceUpdate(BaseModel):
    customer_name: str | None = Field(None, min_length=1, max_length=80)
    customer_contact: str | None = Field(None, max_length=200)
    notes: str | None = Field(None, max_length=5000)
    price_monthly: float | None = Field(None, ge=0)
    expires_at: str | None = Field(None, max_length=40)
    cpu_cores: float | None = Field(None, gt=0)
    memory_gb: int | None = Field(None, gt=0)

    @field_validator("customer_name")
    @classmethod
    def validate_customer(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("客户名称不能为空")
        return value


class InstanceResize(BaseModel):
    cpu_cores: float | None = Field(None, gt=0)
    memory_gb: int | None = Field(None, gt=0)
    disk_gb: int | None = Field(None, ge=1)
    shm_gb: int | None = Field(None, ge=1)
    gpu_ids: list[int] | None = None

    @field_validator("gpu_ids")
    @classmethod
    def validate_gpu_ids(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        cleaned = [int(item) for item in value]
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("GPU 不能重复选择")
        if any(item < 0 or item > 31 for item in cleaned):
            raise ValueError("GPU 编号不合法")
        return sorted(cleaned)


class SecretReset(BaseModel):
    password: str | None = Field(None, min_length=6, max_length=128)
    authorized_keys: str | None = Field(None, max_length=10000)


class ImagePull(BaseModel):
    image: str = Field(..., min_length=1, max_length=300)


class BuildBase(BaseModel):
    tag: str = Field("fastai/base:latest", max_length=200)
    base_image: str = Field(
        "nvidia/cuda:13.0.0-base-ubuntu24.04", max_length=300
    )


class IdleConfigUpdate(BaseModel):
    enabled: bool = False
    image: str = Field("", max_length=300)
    command: str = Field("", max_length=10000)
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("env")
    @classmethod
    def validate_env(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 50:
            raise ValueError("环境变量过多")
        for key, val in value.items():
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key or ""):
                raise ValueError(f"环境变量名不合法: {key}")
            if len(str(val)) > 4096:
                raise ValueError(f"环境变量 {key} 过长")
        return {str(key): str(val) for key, val in value.items()}


class PowerLimitUpdate(BaseModel):
    watts: int = Field(..., ge=50, le=1000)


class SettingsUpdate(BaseModel):
    panel_title: str | None = Field(None, max_length=80)
    public_host: str | None = Field(None, max_length=200)
    default_image: str | None = Field(None, max_length=300)
    currency: str | None = Field(None, max_length=8)
    auto_stop_expired: bool | None = None


class PasswordChange(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class WorkspaceBackupRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    backup_dir: str = Field("", max_length=4096)
