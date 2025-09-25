#!/usr/bin/env python3
"""
Web Interface for Binance Futures Bot
"""
from flask import Flask, render_template, request, jsonify
import threading
import time
import logging
from bot import BasicBot
import os
from dotenv import load_dotenv
from flask import send_file


load_dotenv()

app = Flask(__name__)

# Global bot instance
bot = None
bot_lock = threading.Lock()

def initialize_bot():
    global bot
    api_key = os.getenv("BINANCE_API_KEY")
    api_secret = os.getenv("BINANCE_API_SECRET")
    
    if api_key and api_secret:
        try:
            bot = BasicBot(api_key, api_secret, testnet=True)
            logging.info("Bot initialized successfully")
        except Exception as e:
            logging.error(f"Failed to initialize bot: {e}")


            

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/bot.log')
def get_log_file():
    try:
        return send_file('bot.log', mimetype='text/plain')
    except Exception as e:
        return f"Error reading log file: {e}", 500

@app.route('/api/order', methods=['POST'])
def place_order():
    data = request.json
    
    required_fields = ['symbol', 'side', 'order_type', 'quantity']
    for field in required_fields:
        if field not in data:
            return jsonify({'error': f'Missing field: {field}'}), 400
    
    try:
        with bot_lock:
            if not bot:
                return jsonify({'error': 'Bot not initialized'}), 500
            
            response = bot.place_order(
                symbol=data['symbol'],
                side=data['side'],
                order_type=data['order_type'],
                quantity=float(data['quantity']),
                price=float(data['price']) if data.get('price') else None,
                stop_price=float(data['stop_price']) if data.get('stop_price') else None,
                position_side=data.get('position_side', 'BOTH')
            )
            
            return jsonify({'success': True, 'data': response})
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/balance', methods=['GET'])
def get_balance():
    try:
        with bot_lock:
            if not bot:
                return jsonify({'error': 'Bot not initialized'}), 500
            
            balance = bot.client.futures_account_balance()
            usdt_balance = next((item for item in balance if item['asset'] == 'USDT'), None)
            return jsonify({'success': True, 'data': usdt_balance})
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/positions', methods=['GET'])
def get_positions():
    try:
        with bot_lock:
            if not bot:
                return jsonify({'error': 'Bot not initialized'}), 500
            
            positions = bot.client.futures_position_information()
            open_positions = [p for p in positions if float(p['positionAmt']) != 0]
            return jsonify({'success': True, 'data': open_positions})
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/orders', methods=['GET'])
def get_orders():
    symbol = request.args.get('symbol', 'BTCUSDT')
    try:
        with bot_lock:
            if not bot:
                return jsonify({'error': 'Bot not initialized'}), 500
            
            orders = bot.client.futures_get_open_orders(symbol=symbol)
            return jsonify({'success': True, 'data': orders})
            
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    initialize_bot()
    app.run(debug=True, host='0.0.0.0', port=5000)