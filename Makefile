PY := .venv/bin/python
PIP := .venv/bin/pip

.PHONY: venv model test test-py test-sol m1 stack reset clean up down demo docker-reset

FORGE := $(HOME)/.foundry/bin/forge

venv:
	/opt/homebrew/bin/python3.12 -m venv .venv
	$(PIP) install -q --upgrade pip
	$(PIP) install -q -r requirements.txt

# Sinh dữ liệu mô phỏng và train lại model lượt quét (seed cố định)
model:
	$(PY) scripts/sinh_luot_quet.py

test: test-py test-sol

test-py:
	$(PY) -m pytest -q

test-sol:
	cd contracts && $(FORGE) test

stack:
	PATH="$(HOME)/.foundry/bin:$$PATH" $(PY) scripts/run_stack.py --port 8765

m1:
	PATH="$(HOME)/.foundry/bin:$$PATH" $(PY) scripts/m1_demo.py

reset:
	rm -f deployments/31337.json artifacts/chain_state.json artifacts/m1_stack.db artifacts/m1.db artifacts/m1_web.db artifacts/telegram_outbox.json

up:
	docker compose up -d --build

# Reset Docker: xoá volume DB/Anvil rồi deploy + nạp seed lại từ đầu
docker-reset:
	docker compose down -v
	rm -f deployments/31337.json
	docker compose up -d --build

down:
	docker compose down

demo:
	$(PY) scripts/demo_flow.py

clean:
	rm -rf artifacts/m1.db artifacts/m1_web.db artifacts/m1_summary.json artifacts/ai_conveyor.json artifacts/telegram_outbox.json artifacts/m1_stack.db artifacts/chain_state.json
