UV ?= $(shell command -v uv 2>/dev/null || echo $(HOME)/Library/Python/3.9/bin/uv)
REPO := $(CURDIR)
LABEL := com.ayush.morningbrief
PLIST := $(HOME)/Library/LaunchAgents/$(LABEL).plist

.PHONY: setup brief cloud serve test schedule unschedule logs

setup:            ## install deps, create .env and the SQLite db
	$(UV) sync
	@test -f .env || cp .env.example .env
	@mkdir -p data logs editions
	$(UV) run python -c "from app.db import init_db; init_db()"

brief:            ## build one edition on this Mac (testing only: its database then differs from GitHub's)
	$(UV) run python -m app.pipeline.run

cloud:            ## build today's edition on GitHub now, then pull it
	gh workflow run brief.yml
	@echo "Started. It takes 2-10 minutes; the Mac pulls it within 30 (or run: git pull)."

serve:            ## http://localhost:8000
	$(UV) run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

test:
	$(UV) run pytest

schedule:         ## install the launchd job that pulls new editions from GitHub every 30 minutes
	@mkdir -p logs $(HOME)/Library/LaunchAgents
	sed -e 's|__REPO__|$(REPO)|g' -e 's|__UV__|$(UV)|g' ops/$(LABEL).plist > $(PLIST)
	plutil -lint $(PLIST)
	-launchctl bootout gui/$$(id -u) $(PLIST) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) $(PLIST)
	@echo "Installed $(PLIST). Logs: $(REPO)/logs/pull.log"

unschedule:
	-launchctl bootout gui/$$(id -u) $(PLIST)
	rm -f $(PLIST)

logs:            ## the latest GitHub runs, and the Mac's pulls
	-gh run list --workflow brief.yml --limit 5
	-tail -n 20 logs/pull.log
