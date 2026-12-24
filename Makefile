.PHONY: setup up down test lint eval csms sim mcp admin dashboard

setup:
	python3 -m venv .venv
	.venv/bin/python -m pip install --upgrade pip
	.venv/bin/python -m pip install -r requirements.txt

up:
	python3 -m compileall -q sim csms mcp_server guard agent eval monitor tests
	@echo "Docker Compose is optional; this environment has no Docker runtime."

down:
	@echo "No Docker runtime is active."

test:
	.venv/bin/python -m pytest tests

lint:
	.venv/bin/python -m ruff check .
	.venv/bin/python -m mypy guard mcp_server csms sim agent

eval:
	.venv/bin/python -m pytest -m eval tests

csms:
	.venv/bin/python -m csms

sim:
	.venv/bin/python -m sim

mcp:
	.venv/bin/python -m mcp_server

dashboard:
	cd dashboard && npm run dev

admin:
	.venv/bin/python -c "from approval.admin import main; main()"
