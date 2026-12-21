PYTHON ?= ./virtualenv/bin/python
PIP ?= ./virtualenv/bin/pip

.PHONY: help install save_japanese_cm_videos save_this_month_japanese_cm_videos save_last_month_japanese_cm_videos save_year_month_japanese_cm_videos import_csv_to_youtube_playlist auth_youtube run_monthly_pipeline run_monthly_pipeline_dry_run run_year_month_pipeline csv_to_markdown python

help:
	@echo "Japanese CM Tube"

install:
	$(PIP) install -r requirements.txt

.check_env_yt_api:
ifneq ($(shell test -f ./.env_yt_api && echo -n yes), yes)
	$(error "File '.env_yt_api' is not found, please copy it from '.env_yt_api.example' and put a valid API key in it")
endif

require-%:
	@ if [ "${${*}}" = "" ]; then \
		echo "Environment variable $* not set"; \
		exit 1; \
	fi

save_japanese_cm_videos: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/save_japanese_cm_videos.py

save_this_month_japanese_cm_videos: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/save_japanese_cm_videos.py this_month

save_last_month_japanese_cm_videos: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/save_japanese_cm_videos.py last_month

save_year_month_japanese_cm_videos: .check_env_yt_api require-YEAR require-MONTH
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/save_japanese_cm_videos.py $(YEAR)-$(MONTH)

import_csv_to_youtube_playlist: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/import_csv_to_youtube_playlist.py

auth_youtube: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/helper_auth.py

run_monthly_pipeline: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/monthly_cm_pipeline.py

run_monthly_pipeline_dry_run: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/monthly_cm_pipeline.py --dry-run

run_year_month_pipeline: .check_env_yt_api require-YEAR require-MONTH
	export $$(cat .env_yt_api | xargs) && $(PYTHON) ./scripts/monthly_cm_pipeline.py --month $(YEAR)-$(MONTH)

csv_to_markdown: require-CSV
	$(PYTHON) ./scripts/helper_markdown.py "$(CSV)" $(if $(OUT),-o "$(OUT)") $(if $(EMBED),--embed-style "$(EMBED)")

python: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON)
