#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

echo -e "${CYAN}=== QueryLab Start ===${NC}"

# 1. MySQL
echo -e "${YELLOW}[1/4] Starting MySQL...${NC}"
docker compose up -d mysql
echo -n "  Waiting for healthy"
until docker compose ps mysql --format '{{.Status}}' 2>/dev/null | grep -q "healthy"; do
  echo -n "."
  sleep 2
done
echo -e " ${GREEN}OK${NC}"

# 2. Alembic migration
echo -e "${YELLOW}[2/4] Running migrations...${NC}"
cd "$SCRIPT_DIR/fastapi-app"
uv run alembic upgrade head 2>&1 | tail -1
cd "$SCRIPT_DIR"

# 3. Seed data (if empty)
ROW_COUNT=$(docker exec querylab-mysql mysql -u querylab -pquerylab_pass querylab_fastapi -sN -e "SELECT COUNT(*) FROM products" 2>/dev/null || echo "0")
if [ "$ROW_COUNT" -lt "100" ]; then
  echo -e "${YELLOW}[3/4] Seeding data (--small)...${NC}"
  cd "$SCRIPT_DIR/fastapi-app"
  uv run python ../data-seed/generate_data.py --small
  cd "$SCRIPT_DIR"
else
  echo -e "${YELLOW}[3/4] Seed data exists (${ROW_COUNT} products), skipping${NC}"
fi

# 4. Start FastAPI + Dashboard
echo -e "${YELLOW}[4/4] Starting servers...${NC}"

cd "$SCRIPT_DIR/fastapi-app"
QUERYLAB_MODE=debug uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 &
FASTAPI_PID=$!

cd "$SCRIPT_DIR/dashboard"
npm run dev -- --port 5173 &
DASHBOARD_PID=$!

cd "$SCRIPT_DIR"

echo ""
echo -e "${GREEN}=== QueryLab Running ===${NC}"
echo -e "  FastAPI:    ${CYAN}http://localhost:8000${NC}  (API docs: /docs)"
echo -e "  Dashboard:  ${CYAN}http://localhost:5173${NC}"
echo -e "  MySQL:      ${CYAN}localhost:3306${NC}"
echo ""
echo -e "  Press ${YELLOW}Ctrl+C${NC} to stop all services"

cleanup() {
  echo ""
  echo -e "${YELLOW}Stopping services...${NC}"
  kill $FASTAPI_PID $DASHBOARD_PID 2>/dev/null
  wait $FASTAPI_PID $DASHBOARD_PID 2>/dev/null
  echo -e "${GREEN}Done.${NC} (MySQL still running — use 'docker compose down' to stop)"
}

trap cleanup INT TERM
wait
