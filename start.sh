#!/bin/bash
# Start the bot (development mode)

cd "$(dirname "$0")"

if [ ! -d "venv" ]; then
    echo "❌ Virtual environment not found. Run ./setup.sh first"
    exit 1
fi

if [ ! -f ".env" ]; then
    echo "❌ .env file not found. Copy .env.example and configure it"
    exit 1
fi

echo "🚀 Starting bot..."
source venv/bin/activate
python bot.py
