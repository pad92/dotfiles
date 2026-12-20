.DEFAULT_GOAL := help

# A Git hook run from a linked worktree inherits GIT_DIR and GIT_INDEX_FILE.
# Tests that create repositories of their own would then act on this one:
# `git init` turns it bare and `git config` writes their identity into it.
# Every variable from `git rev-parse --local-env-vars` is dropped for recipes,
# so git commands find their repository from their working directory.
unexport GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS \
	GIT_CONFIG_COUNT GIT_OBJECT_DIRECTORY GIT_DIR GIT_WORK_TREE \
	GIT_IMPLICIT_WORK_TREE GIT_GRAFT_FILE GIT_INDEX_FILE GIT_NO_REPLACE_OBJECTS \
	GIT_REPLACE_REF_BASE GIT_PREFIX GIT_SHALLOW_FILE GIT_COMMON_DIR

# ---------------------------------------------------------------------------
# Run options, set on the command line: make check TAGS=dotfiles HOST=PadsP5560
# ---------------------------------------------------------------------------
# Playbook of ansible/ to run. Only site exists; TAGS=obs runs its OBS profile.
PLAYBOOK ?= site
# Host of ansible/inventory.yml configured over SSH, this machine by default.
# The short hostname, as the hostname fact that tasks/target.yml checks.
HOST ?= $(shell uname -n | cut -d. -f1)
# Comma-separated tag lists passed to --tags and --skip-tags.
TAGS ?=
SKIP_TAGS ?=
# Any non-empty value asks for the sudo password (--ask-become-pass).
BECOME_PASS ?=
# Any other ansible-playbook option, for example "-e packages_upgrade_system=true".
ANSIBLE_ARGS ?=
# Mitogen strategy: auto uses it when the Python of ansible-playbook can import
# ansible_mitogen, 1 requires it, 0 keeps the stock linear strategy.
MITOGEN ?= auto

# Tools and paths
PYTHON ?= python3
ANSIBLE_PLAYBOOK ?= ansible-playbook
ANSIBLE_GALAXY ?= ansible-galaxy
# Collections pinned in ansible/requirements.yml, installed where ansible.cfg
# looks for them first.
GALAXY_REQUIREMENTS := ansible/requirements.yml
GALAXY_COLLECTIONS_PATH := .ansible/collections
ANSIBLE_LINT ?= ansible-lint
COVERAGE ?= $(PYTHON) -m coverage
YAMLLINT ?= yamllint
YAMLLINT_CONFIG := .yamllint
# Home whose dotfile backups and broken links make clean removes. DRY_RUN=1
# only lists; 0 or empty removes, and any other value is refused.
CLEAN_ROOT ?= $(HOME)
DRY_RUN ?=
# Interpreter of ansible-playbook, which clean_obsolete.py needs to import
# Ansible: PYTHON may lack it when Ansible comes from pipx or a virtualenv.
# Evaluated only when make clean runs.
ANSIBLE_PYTHON ?= $(or $(shell $(ANSIBLE_PLAYBOOK) --version 2>/dev/null | \
	sed -n 's/^ *python version = .*(\(.*\))$$/\1/p'),$(PYTHON))
# Opens the built documentation site (make pages).
XDG_OPEN ?= xdg-open
# Output path for the Hyprland showcase screenshot
SCREENSHOT ?= dist/hyprland.webp

# Playbooks that configure an inventory host.
PLAYBOOKS := site
# Vault files are encrypted, not YAML: yamllint skips them.
ANSIBLE_YAML_FILES := $(filter-out ansible/group_vars/all/vault%,$(wildcard \
	ansible/site.yml ansible/inventory.yml \
	ansible/tasks/*.yml ansible/group_vars/*/*.yml ansible/host_vars/*.yml \
	ansible/roles/*/defaults/*.yml ansible/roles/*/tasks/*.yml \
	ansible/roles/*/vars/*.yml))

# Vault is optional: export the local password file only when it exists. The
# environment also reaches nested Ansible commands such as ansible-inventory.
DOTFILES_VAULT_PASSWORD_FILE ?= $(CURDIR)/.vault
ANSIBLE_VAULT_ENV = $(if $(wildcard $(DOTFILES_VAULT_PASSWORD_FILE)),ANSIBLE_VAULT_PASSWORD_FILE="$(DOTFILES_VAULT_PASSWORD_FILE)")
# ansible.cfg is named explicitly: Ansible ignores it in a world-writable
# directory, and the targets may run from elsewhere with make -C.
ANSIBLE_BASE_ENV = ANSIBLE_CONFIG="$(CURDIR)/ansible.cfg" $(ANSIBLE_VAULT_ENV)
# Environment of the playbook runs. Commands that run no play, such as make
# clean, take ANSIBLE_BASE_ENV and never depend on the Mitogen setting.
ANSIBLE_ENV = $(ANSIBLE_BASE_ENV) $(MITOGEN_ENV)

# Mitogen is set in the environment, not in ansible.cfg: a strategy Ansible
# cannot load stops every play, and the CI, the first deploy and a pip install
# of ansible-core have no Mitogen. Its strategy directory sits in the
# ansible_mitogen package of the interpreter that runs ansible-playbook.
MITOGEN_FIND = $(shell "$(ANSIBLE_PYTHON)" -c 'import os, ansible_mitogen; \
	d = os.path.join(os.path.dirname(ansible_mitogen.__file__), "plugins", "strategy"); \
	print(d if os.path.isfile(os.path.join(d, "mitogen_linear.py")) else "")' 2>/dev/null)
# Resolved on first use, then kept: each lookup runs ansible-playbook --version.
MITOGEN_STRATEGY_PLUGINS = $(eval MITOGEN_STRATEGY_PLUGINS := $(MITOGEN_RESOLVE))$(MITOGEN_STRATEGY_PLUGINS)
MITOGEN_RESOLVE = $(if $(filter-out auto 0 1,$(MITOGEN)),$(error MITOGEN=$(MITOGEN) is not auto, 0 or 1))$(if \
	$(filter 0,$(MITOGEN)),,$(or $(MITOGEN_FIND),$(if $(filter 1,$(MITOGEN)),$(error \
	MITOGEN=1 but $(ANSIBLE_PYTHON) cannot import ansible_mitogen: install the mitogen package))))
# Mitogen runs the become executable as one program, so the "env TERM=dumb
# sudo" of ansible.cfg would be looked up as a single command name. Its sudo
# talks to a pseudo-terminal of its own and does not parse module output from
# the TTY, so plain sudo is enough here.
MITOGEN_ENV = $(if $(MITOGEN_STRATEGY_PLUGINS),ANSIBLE_STRATEGY_PLUGINS="$(MITOGEN_STRATEGY_PLUGINS)" \
	ANSIBLE_STRATEGY=mitogen_linear ANSIBLE_SUDO_EXE=sudo)

# $(call run_playbook,<extra options>): run PLAYBOOK on HOST. The selection
# options come first, so ANSIBLE_ARGS can still add to or override them.
# PLAYBOOK must be exactly one of PLAYBOOKS: filter-out takes PLAYBOOK as text,
# so a % in it is not a wildcard. $(error) is expanded when the recipe runs, so
# an unknown PLAYBOOK only stops the targets that use it.
run_playbook = $(if $(and $(filter 1,$(words $(PLAYBOOK))),$(if $(filter-out $(PLAYBOOKS),$(PLAYBOOK)),,valid)),,$(error PLAYBOOK=$(PLAYBOOK) is not one of: $(PLAYBOOKS)))$(ANSIBLE_ENV) \
	$(ANSIBLE_PLAYBOOK) "$(CURDIR)/ansible/$(PLAYBOOK).yml" --limit "$(HOST)" \
	$(if $(TAGS),--tags "$(TAGS)") $(if $(SKIP_TAGS),--skip-tags "$(SKIP_TAGS)") \
	$(if $(BECOME_PASS),--ask-become-pass) $(1) $(ANSIBLE_ARGS)

.PHONY: help deploy check plan tags tasks install install-obs galaxy galaxy-force \
	verify lint lint-ansible test test-python test-shell coverage pages screenshot \
	clean

help: ## Show this help
	@printf 'Usage: make <target> [VARIABLE=value ...]\n\nTargets:\n'
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN{FS=":.*## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'
	@printf '\nVariables of the Ansible targets:\n'
	@printf '  \033[36m%-18s\033[0m %s\n' \
		'PLAYBOOK=$(PLAYBOOK)' 'playbook of ansible/ (only $(PLAYBOOKS))' \
		'HOST=$(HOST)' 'inventory host, or a pattern such as all' \
		'TAGS=a,b' 'run only these tags, TAGS=obs for OBS alone (make tags lists them)' \
		'SKIP_TAGS=a,b' 'skip these tags' \
		'BECOME_PASS=1' 'ask for the sudo password' \
		'MITOGEN=$(MITOGEN)' 'Mitogen strategy: auto (when installed), 1 (required) or 0 (off)' \
		'ANSIBLE_ARGS=...' 'any other ansible-playbook option'

## Ansible runs ---------------------------------------------------------------

deploy: ## Apply PLAYBOOK to HOST (TAGS, SKIP_TAGS, BECOME_PASS, ANSIBLE_ARGS)
	$(call run_playbook)

check: ## Preview deploy without changing HOST (--check, diffs shown)
	$(call run_playbook,--check)

# The plan stops after package selection. Tag selection or extra arguments
# could bypass the stop or override the read-only action.
plan: ## Print the package plan of HOST and change nothing (no tags or extra arguments)
	$(if $(TAGS)$(SKIP_TAGS),$(error make plan takes no TAGS or SKIP_TAGS: they could skip the stop after the package plan and change HOST))
	$(if $(ANSIBLE_ARGS),$(error make plan takes no ANSIBLE_ARGS: extra options can override the read-only action or select mutating roles))
	$(call run_playbook,-e packages_action=plan)

# Listing runs no task, so it never needs the sudo password.
tags tasks: override BECOME_PASS :=

tags: ## List the tags of PLAYBOOK
	$(call run_playbook,--list-tags)

tasks: ## List the tasks that deploy would run with the current TAGS
	$(call run_playbook,--list-tasks)

# Former names, kept for scripts and habits.
install: deploy ## Same as deploy

# install-obs has its own recipe: as a prerequisite, deploy would run only
# once, so `make install install-obs` would skip the OBS profile. It also
# forces TAGS=obs and clears SKIP_TAGS, because site.yml only switches to the
# OBS profile when obs is the only tag.
install-obs: override PLAYBOOK := site
install-obs: override TAGS := obs
install-obs: override SKIP_TAGS :=
install-obs: ## Same as deploy TAGS=obs: install OBS only, with its demo scenes
	$(call run_playbook)

# $(call clean_obsolete,<extra options>)
clean_obsolete = $(ANSIBLE_BASE_ENV) "$(ANSIBLE_PYTHON)" scripts/clean_obsolete.py --root "$(CLEAN_ROOT)" $(1)

clean: ## Remove dotfile and /etc backups, migration leftovers, retired packages and broken links (DRY_RUN=1 lists)
	$(if $(filter-out 0 1,$(DRY_RUN)),$(error DRY_RUN=$(DRY_RUN) is not 0 or 1))
	@$(call clean_obsolete,$(if $(filter 1,$(DRY_RUN)),--dry-run))

## Ansible collections ------------------------------------------------------

# $(call galaxy_install,<extra options>)
galaxy_install = $(ANSIBLE_GALAXY) collection install -r "$(CURDIR)/$(GALAXY_REQUIREMENTS)" \
	-p "$(CURDIR)/$(GALAXY_COLLECTIONS_PATH)" $(1)

galaxy: ## Install the pinned collections that are missing or at another version
	$(call galaxy_install)

galaxy-force: ## Reinstall the collections of requirements.yml even when installed (--force)
	$(call galaxy_install,--force)

## Repository checks ---------------------------------------------------------

verify: lint test ## Run every static check and test suite (lint, then test)

lint: lint-ansible ## Lint and syntax-check the Ansible project

lint-ansible: ## Run Ansible lint, yamllint, and playbook syntax checks
	$(ANSIBLE_LINT) $(PLAYBOOKS:%=ansible/%.yml)
	$(YAMLLINT) -c $(YAMLLINT_CONFIG) $(ANSIBLE_YAML_FILES)
	$(foreach playbook,$(PLAYBOOKS),$(ANSIBLE_PLAYBOOK) ansible/$(playbook).yml --syntax-check &&) true

test: test-python test-shell ## Run the Python and shell test suites

test-python: ## Run the Python unit tests in parallel, longest first (JOBS=N, default: CPU count)
	$(PYTHON) scripts/ci/run_unit_tests.py

coverage: ## Run the Python unit tests with coverage and enforce .coveragerc floor
	$(PYTHON) scripts/ci/run_unit_tests.py --coverage
	$(COVERAGE) report

test-shell: ## Run the shell integration tests
	sh tests/hybrid-gpu.sh
	bash tests/awww-monitor-scale.sh
	bash tests/hyprlock-playerctlock.sh
	bash tests/hyprlock-carousel-idle.sh
	bash tests/power-on-battery.sh
	bash tests/claude-statusline.sh
	bash tests/cliphist-rofi.sh
	bash tests/hypr-keybinds.sh
	bash tests/rofi-toggle.sh
	bash tests/mako-dismiss-all.sh
	bash tests/hypr-screenshot.sh
	bash tests/hypr-record.sh
	bash tests/vault-toggle.sh
	bash tests/backup.sh
	zsh tests/arch-clean-no-orphans.zsh
	zsh tests/git-pull-recursive.zsh
	zsh tests/voice.zsh
	zsh tests/zsh-completion.zsh

## Documentation --------------------------------------------------------------

# CI=1 makes build_pages.sh fail, as in the Pages jobs, when the markdown
# module is missing instead of skipping the build like the post-commit hook.
pages: ## Build the documentation site into public/ like the Pages jobs, then open it
	CI=1 sh scripts/ci/build_pages.sh
	$(XDG_OPEN) "$(CURDIR)/public/index.html"

screenshot: ## Render the Hyprland showcase still and animated demo next to $(SCREENSHOT)
	@DOTFILES_REPOSITORY="$(CURDIR)" OUT="$(SCREENSHOT)" \
		ansible/roles/dotfiles/files/home/.bin/hypr-screenshot.sh
