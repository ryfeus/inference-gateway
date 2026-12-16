.PHONY: setup check test verify live live-phase2 live-phase2b live-phase3 live-phase4 live-phase5 live-phase6 live-phase7 live-phase8 live-phase85 live-phase86 live-phase9a live-phase9b live-phase9c live-phase10 live-phase11 live-phase13 live-phase14 tf-fmt tf-validate

UV_CACHE_DIR ?= $(CURDIR)/.uv-cache
UV_PYTHON_INSTALL_DIR ?= $(CURDIR)/.uv-python

setup:
	UV_CACHE_DIR=$(UV_CACHE_DIR) UV_PYTHON_INSTALL_DIR=$(UV_PYTHON_INSTALL_DIR) uv sync --frozen --all-groups

check:
	./scripts/verify --fast

test:
	UV_CACHE_DIR=$(UV_CACHE_DIR) UV_PYTHON_INSTALL_DIR=$(UV_PYTHON_INSTALL_DIR) uv run --frozen pytest

verify:
	./scripts/verify --full

live:
	./scripts/lab live

live-phase2:
	./scripts/lab live-phase2

live-phase2b:
	./scripts/lab live-phase2b

live-phase3:
	./scripts/lab live-phase3

live-phase4:
	./scripts/lab live-phase4

live-phase5:
	./scripts/lab live-phase5

live-phase6:
	./scripts/lab live-phase6

live-phase7:
	./scripts/lab live-phase7

live-phase8:
	./scripts/lab live-phase8

live-phase85:
	./scripts/lab live-phase85

live-phase86:
	./scripts/lab live-phase86

live-phase9a:
	./scripts/lab live-phase9a

live-phase9b:
	./scripts/lab live-phase9b

live-phase9c:
	./scripts/lab live-phase9c

live-phase10:
	./scripts/lab live-phase10

live-phase13:
	./scripts/lab live-phase13

live-phase14:
	./scripts/lab live-phase14

.PHONY: live-phase15 live-phase16
live-phase15:
	./scripts/lab live-phase15

live-phase16:
	./scripts/lab live-phase16

live-phase11:
	./scripts/lab live-phase11

tf-fmt:
	terraform fmt -check -recursive infra

tf-validate:
	terraform -chdir=infra/app init -backend=false
	terraform -chdir=infra/app validate

.PHONY: live-phase17a
live-phase17a:
	./scripts/lab live-phase17a

.PHONY: live-phase17b
live-phase17b:
	./scripts/lab live-phase17b

.PHONY: live-phase19
live-phase19:
	./scripts/lab live-phase19

.PHONY: live-phase20
live-phase20:
	./scripts/lab live-phase20

.PHONY: live-phase21
live-phase21:
	./scripts/lab live-phase21

.PHONY: phase24 live-phase24
# Historical evidence only. Both targets are offline.
live-phase24: phase24
phase24:
	MPLBACKEND=Agg MPLCONFIGDIR=$(CURDIR)/.lab/24/mpl MLFLOW_DISABLE_TELEMETRY=true uv run --frozen --extra trial python benchmarks/cost_report.py .lab/24/replay --tracking .lab/24/tracking

.PHONY: live-phase23
live-phase23:
	./scripts/lab live-phase23

.PHONY: live-phase26
live-phase26:
	./scripts/lab live-phase26
