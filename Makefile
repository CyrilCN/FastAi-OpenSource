.PHONY: test dev base host panel

PYTHON ?= .venv/bin/python
DOCKER_HOST ?= unix:///run/fastai-docker.sock

test:
	$(PYTHON) -m pytest -q

dev:
	FASTAI_DEV_MODE=1 \
	FASTAI_DATA_ROOT=$(CURDIR)/data/devroot \
	FASTAI_DOCKER_SOCKET=unix:///var/run/docker.sock \
	FASTAI_QUOTA_MODE=soft \
	$(PYTHON) -m uvicorn app.main:app --host 127.0.0.1 --port 8788 --reload

base:
	docker -H $(DOCKER_HOST) build \
		-t fastai/base:latest \
		--build-arg BASE_IMAGE=nvidia/cuda:13.0.0-base-ubuntu24.04 \
		docker/base

# Run these from an interactive shell:
host:
	sudo bash scripts/setup_host.sh --format

panel:
	sudo bash scripts/install_panel.sh
