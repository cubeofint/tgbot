#!/bin/bash
# Quick start script for Telegram Moderation Bot

set -euo pipefail

cd "$(dirname "$0")"

echo "🚀 Starting Telegram Bot Setup..."

if ! command -v python3.11 &> /dev/null; then
    echo "❌ Python 3.11 not found. Installing..."
    sudo apt update
    sudo apt install -y python3.11 python3.11-venv python3-pip
fi

if ! command -v psql &> /dev/null; then
    echo "❌ PostgreSQL not found. Installing..."
    sudo apt update
    sudo apt install -y postgresql postgresql-contrib
    sudo systemctl start postgresql
    sudo systemctl enable postgresql
    echo "✅ PostgreSQL installed. Create DB/user with:"
    echo "   ./setup-db.sh"
    exit 1
fi

if [ ! -d "venv" ]; then
    echo "📦 Creating virtual environment..."
    python3.11 -m venv venv
fi

echo "📥 Installing dependencies..."
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

if [ ! -f ".env" ]; then
    echo "⚠️  No .env file found. Copying from example..."
    cp .env.example .env
    echo "❗ Edit .env (BOT_TOKEN, ADMIN_ID, LOGS_CHANNEL_ID, DB_*), then run ./setup-db.sh"
    exit 1
fi

echo ""
echo "✅ Setup complete!"
echo ""
echo "Next steps:"
echo "  1. ./setup-db.sh   # if DB user is not ready yet"
echo "  2. nano .env"
echo "  3. ./start.sh"
echo ""
echo "Systemd (edit paths in telegram-bot.service first):"
echo "  sudo cp telegram-bot.service /etc/systemd/system/"
echo "  sudo systemctl daemon-reload"
echo "  sudo systemctl enable --now telegram-bot"
