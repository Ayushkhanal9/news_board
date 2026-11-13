UV ?= $(shell command -v uv 2>/dev/null || echo $(HOME)/Library/Python/3.9/bin/uv)
REPO := $(CURDIR)
LABEL := com.ayush.morningbrief
PLIST := $(HOME)/Library/LaunchAgents/$(LABEL).plist

.PHONY: setup brief serve test schedule unschedule logs

setup:            ## install deps, create .env and the SQLite db
	$(UV) sync
	@test -f .env || cp .env.example .env
	@mkdir -p data logs editions
	$(UV) run python -c "from app.db import init_db; init_db()"

brief:            ## run one edition now
	$(UV) run python -m app.pipeline.run

serve:            ## http://localhost:8000
	$(UV) run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

test:
	$(UV) run pytest

schedule:         ## install the launchd job for 6:30 a.m. (Mac local time)
	@mkdir -p logs $(HOME)/Library/LaunchAgents
	sed -e 's|__REPO__|$(REPO)|g' -e 's|__UV__|$(UV)|g' ops/$(LABEL).plist > $(PLIST)
	plutil -lint $(PLIST)
	-launchctl bootout gui/$$(id -u) $(PLIST) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) $(PLIST)
	@echo "Installed $(PLIST). Logs: $(REPO)/logs/brief.log"

unschedule:
	-launchctl bootout gui/$$(id -u) $(PLIST)
	rm -f $(PLIST)

logs:
	tail -n 50 logs/brief.log
