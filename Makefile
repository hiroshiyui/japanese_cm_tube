PYTHON ?= ./virtualenv/bin/python
PIP ?= ./virtualenv/bin/pip

SHIORAMEN_DIR ?= $(HOME)/MyProjects/ShioRamen
LLM_SERVER ?= $(SHIORAMEN_DIR)/bin/llama-server
LLM_MODEL ?= $(SHIORAMEN_DIR)/models/gemma-4-12B-it-qat-UD-Q4_K_XL.gguf
LLM_PORT ?= 8080
PREVIEW_PORT ?= 8000

.PHONY: help install start_llm_server save_japanese_cm_videos save_this_month_japanese_cm_videos save_last_month_japanese_cm_videos save_year_month_japanese_cm_videos import_csv_to_youtube_playlist auth_youtube run_monthly_pipeline run_monthly_pipeline_dry_run run_year_month_pipeline csv_to_markdown preview_markdown python test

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

start_llm_server:
	LD_LIBRARY_PATH="$(dir $(LLM_SERVER))" "$(LLM_SERVER)" -m "$(LLM_MODEL)" --host 127.0.0.1 --port $(LLM_PORT) -c 8192 -np 1 -ngl 99 --jinja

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

# YouTube embeds need an HTTP referrer (otherwise Error 153), so serve the page from localhost.
preview_markdown: require-MD
	pandoc -f gfm -t html -s --metadata title="$(basename $(notdir $(MD)))" "$(MD)" | sed 's/<iframe /<iframe loading="lazy" /g' > "$(MD:.md=.html)"
	@echo "Open http://127.0.0.1:$(PREVIEW_PORT)/$(notdir $(MD:.md=.html)) (Ctrl+C to stop)"
	$(PYTHON) -m http.server $(PREVIEW_PORT) --bind 127.0.0.1 --directory "$(dir $(MD))"

# Uses simulated YouTube and LLM answers: no API key, quota, or server needed.
test:
	$(PYTHON) -m unittest discover -s tests

python: .check_env_yt_api
	export $$(cat .env_yt_api | xargs) && $(PYTHON)
