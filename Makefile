# Python environment of every target: the active virtualenv (tox, an activated
# shell), otherwise .venv, created with $(BASE_PYTHON) on first use. With
# `make <target> VENV=` the commands found on the PATH are used instead (Docker
# images that install into the system Python).
VENV ?= $(or $(VIRTUAL_ENV),$(CURDIR)/.venv)
BASE_PYTHON ?= python3

ifneq ($(VENV),)
VENV_DIR := $(abspath $(VENV))
BIN := $(VENV_DIR)/bin/
VENV_PYTHON := $(BIN)python
# Test and site requirements installed in the virtualenv, again when they change
DEV_DEPS := $(VENV_DIR)/.installed
# Scripts started through their shebang (sandbox/manage.py, test_migrations.sh)
export PATH := $(VENV_DIR)/bin:$(PATH)
export VIRTUAL_ENV := $(VENV_DIR)
endif

PYTHON = $(BIN)python
PIP = $(PYTHON) -m pip
PYTEST = $(BIN)pytest

# These targets are not files
.PHONY: build_sandbox clean compile_translations coverage css docs extract_translations help install install-python \
 install-test install-js lint release retest sandbox_clean sandbox_image sandbox test todo venv package

help: ## Display this help message
	@echo "Please use \`make <target>\` where <target> is one of"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; \
	{printf "\033[36m%-40s\033[0m %s\n", $$1, $$2}'

##################
# Install commands
##################
# The khafa site (sandbox/) also needs the runtime dependencies of the
# production image, at the versions of the image (docker/prod/constraints.txt)
SITE_DEPS = -r docker/prod/requirements.txt -c docker/prod/constraints.txt

install: assets $(VENV_PYTHON) ## Install requirements for local development and production
	$(PIP) install -e .[test] $(SITE_DEPS) --upgrade --upgrade-strategy=eager
	$(if $(DEV_DEPS),touch $(DEV_DEPS))

install-migrations-testing-requirements: $(VENV_PYTHON) ## Install migrations testing requirements
	$(PIP) install -r requirements_migrations.txt

assets: ## Install static assets
	npm install
	npm run build

venv: $(DEV_DEPS) ## Create the virtual env and install test, production and docs requirements
	$(PIP) install -r docs/requirements.txt

ifneq ($(VENV),)
$(VENV_PYTHON):
	$(BASE_PYTHON) -m venv $(VENV_DIR) --upgrade-deps

$(DEV_DEPS): pyproject.toml docker/prod/requirements.txt docker/prod/constraints.txt | $(VENV_PYTHON)
	$(PIP) install -e .[test] $(SITE_DEPS)
	touch $@
endif

#############################
# Sandbox management commands
#############################
sandbox: install build_sandbox ## Install requirements and create a sandbox

build_sandbox: sandbox_clean sandbox_load_user sandbox_load_data ## Creates a sandbox from scratch

sandbox_clean: ## Clean sandbox images,cache,static and database
	# Remove media
	-rm -rf sandbox/public/media/images
	-rm -rf sandbox/public/media/cache
	-rm -rf sandbox/public/static
	-rm -f sandbox/db.sqlite
	# Create database
	$(PYTHON) sandbox/manage.py migrate

sandbox_load_user: ## Load user data into sandbox
	$(PYTHON) sandbox/manage.py loaddata sandbox/fixtures/auth.json

sandbox_load_data: ## Import fixtures and collect static
	# Import some fixtures. Order is important as JSON fixtures include primary keys
	$(PYTHON) sandbox/manage.py loaddata sandbox/fixtures/child_products.json
	$(PYTHON) sandbox/manage.py oscar_import_catalogue sandbox/fixtures/*.csv
	$(PYTHON) sandbox/manage.py oscar_import_catalogue_images sandbox/fixtures/images.tar.gz
	$(PYTHON) sandbox/manage.py oscar_populate_countries --initial-only
	$(PYTHON) sandbox/manage.py loaddata sandbox/fixtures/pages.json sandbox/fixtures/legal_pages.json sandbox/fixtures/ranges.json sandbox/fixtures/offers.json
	$(PYTHON) sandbox/manage.py loaddata sandbox/fixtures/orders.json
	$(PYTHON) sandbox/manage.py clear_index --noinput
	$(PYTHON) sandbox/manage.py update_index catalogue
	$(PYTHON) sandbox/manage.py thumbnail cleanup
	$(PYTHON) sandbox/manage.py collectstatic --noinput

sandbox_image: ## Build latest docker image of django-oscar-sandbox
	docker build -t django-oscar-sandbox:latest .

##################
# Tests and checks
##################
test: $(DEV_DEPS) ## Run tests
	$(PYTEST)

retest: $(DEV_DEPS) ## Run failed tests only
	$(PYTEST) --lf

coverage: $(DEV_DEPS) ## Generate coverage report
	$(PYTEST) --cov=oscar --cov-report=term-missing

lint: $(DEV_DEPS)
	@$(BIN)black --check --exclude "migrations/*" src/oscar/
	@$(BIN)black --check --exclude "migrations/*" tests/
	@$(BIN)pylint setup.py src/oscar/
	@$(BIN)pylint setup.py tests/


black: $(DEV_DEPS)
	@$(BIN)black --exclude "migrations/*" src/oscar/
	@$(BIN)black --exclude "migrations/*" tests/

test_migrations: install-migrations-testing-requirements ## Tests migrations
	cd sandbox && ./test_migrations.sh

#######################
# Translations Handling
#######################
extract_translations: ## Extract strings and create source .po files
	cd src/oscar; $(BIN)django-admin makemessages -a

compile_translations: ## Compile translation files and create .mo files
	cd src/oscar; $(BIN)django-admin compilemessages

######################
# Project Management
######################
clean: ## Remove files not in source control
	find . -type f -name "*.pyc" -delete
	rm -rf nosetests.xml coverage.xml htmlcov *.egg-info *.pdf dist violations.txt

docs: venv ## Compile docs
	$(MAKE) -C docs html SPHINXBUILD=$(BIN)sphinx-build

todo: ## Look for areas of the code that need updating when some event has taken place (like Oscar dropping support for a Django version)
	-grep -rnH TODO *.txt
	-grep -rnH TODO src/oscar/apps/
	-grep -rnH "django.VERSION" src/oscar/apps

package: clean
	$(PIP) install --upgrade pip setuptools twine wheel
	npm ci
	rm -rf src/oscar/static/
	rm -rf dist/
	rm -rf build/
	npm run build
	$(PYTHON) setup.py clean --all
	$(PYTHON) setup.py sdist bdist_wheel

release: package ## Creates release
	$(BIN)twine upload dist/*
