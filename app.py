from flask import Flask, request, jsonify
import json, os, asyncio, httpx, time
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
import binascii

app = Flask(__name__)
ACCOUNTS_FILE = 'a.json'

# مفاتيح التشفير
KEY = bytes([89, 103, 38, 116, 99, 37, 68, 69, 117, 104, 54, 37, 90, 99, 94, 56])
IV = bytes([54, 111, 121, 90, 68, 114, 50, 50, 69, 51, 121, 99, 104, 106, 77, 37])

# ضبط الأداء
CONCURRENCY = 50        # عدد الاتصالات المتزامنة (تغيير لتناسب مواردك)
REQUEST_TIMEOUT = 6.0   # ثواني لكل طلب http
MAX_RETRIES = 1         # عدد مرات إعادة المحاولة إذا نسبة النجاح < 40%
RETRY_WAIT = 1.0        # ثواني انتظار بين المحاولات

# --------------------------------------------

def load_accounts():
    if os.path.exists(ACCOUNTS_FILE):
        with open(ACCOUNTS_FILE) as f:
            return json.load(f)
    return {}

def encrypt_data(plain_text):
    # يدخل plain_text كسلسلة hex (مثل "08a7...") ونحوّلها إلى بايت ونشفّر
    if isinstance(plain_text, str):
        plain_bytes = bytes.fromhex(plain_text)
    else:
        plain_bytes = plain_text
    cipher = AES.new(KEY, AES.MODE_CBC, IV)
    cipher_text = cipher.encrypt(pad(plain_bytes, AES.block_size))
    return cipher_text.hex()

def encode_id(number):
    number = int(number)
    encoded_bytes = []
    while True:
        byte = number & 0x7F
        number >>= 7
        if number:
            byte |= 0x80
        encoded_bytes.append(byte)
        if not number:
            break
    return bytes(encoded_bytes).hex()

# --------------------------------------------

async def fetch_token(client, uid, pwd):
    url = f"https://jwt-maker-danger.vercel.app/token?uid={uid}&password={pwd}"
    try:
        r = await client.get(url, timeout=REQUEST_TIMEOUT)
        data = r.json()
        return data.get("token"), None
    except Exception as e:
        return None, str(e)

async def send_friend_request(client, token, enc_data):
    url = "https://clientbp.ggblueshark.com/RequestAddingFriend"
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Unity-Version": "2018.4.11f1",
        "X-GA": "v1 1",
        "ReleaseVersion": "OB50",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "Dalvik/2.1.0 (Linux; Android 9)",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip"
    }
    try:
        r = await client.post(url, headers=headers, content=bytes.fromhex(enc_data), timeout=REQUEST_TIMEOUT)
        return r.status_code, None
    except Exception as e:
        return 500, str(e)

# مهمة لكل حساب: تجلب التوكن ثم ترسل الطلب إذا وُجد توكن
async def process_account(client, sem, acc_uid, pwd, enc_data):
    async with sem:
        token, err = await fetch_token(client, acc_uid, pwd)
        if not token:
            return {"uid": acc_uid, "token_ok": False, "status_code": None, "error": err}
        status_code, err2 = await send_friend_request(client, token, enc_data)
        return {"uid": acc_uid, "token_ok": True, "status_code": status_code, "error": err2}

# --------------------------------------------

@app.route('/SPM', methods=['GET'])
def like_handler():
    uid = request.args.get("uid")
    if not uid:
        return jsonify({"error": "يجب تقديم UID"}), 400

    accounts = load_accounts()
    if not accounts:
        return jsonify({"error": "ملف الحسابات فارغ"}), 400

    enc_id = encode_id(uid)
    payload = f"08a7c4839f1e10{enc_id}1801"
    enc_data = encrypt_data(payload)

    async def process_all():
        attempt = 0
        final_stats = None

        # ضبط حدود الاتصال ل httpx لتسريع الأداء
        limits = httpx.Limits(max_connections=CONCURRENCY*2, max_keepalive_connections=CONCURRENCY)
        timeout = httpx.Timeout(REQUEST_TIMEOUT)

        while attempt <= MAX_RETRIES:
            total_accounts = len(accounts)
            success_requests = 0
            failed_requests = 0
            valid_tokens = 0
            failed_tokens = 0

            sem = asyncio.Semaphore(CONCURRENCY)

            async with httpx.AsyncClient(limits=limits) as client:
                # أنشئ مهمة لكل حساب التي تجلب التوكن وترسل الطلب فورًا
                tasks = [process_account(client, sem, acc_uid, pwd, enc_data) for acc_uid, pwd in accounts.items()]
                results = await asyncio.gather(*tasks, return_exceptions=False)

                for res in results:
                    if not res.get("token_ok"):
                        failed_tokens += 1
                    else:
                        valid_tokens += 1
                        status = res.get("status_code")
                        if status == 200:
                            success_requests += 1
                        else:
                            failed_requests += 1

            success_rate = (success_requests / total_accounts) * 100 if total_accounts else 0.0
            final_stats = {
                "attempt": attempt + 1,
                "📌 الهدف": uid,
                "📊 إحصائيات": {
                    "إجمالي الحسابات": total_accounts,
                    "توكنات صالحة": valid_tokens,
                    "توكنات فاشلة": failed_tokens,
                    "طلبات ناجحة": success_requests,
                    "طلبات فاشلة": failed_requests,
                    "نسبة النجاح": f"{success_rate:.2f}%"
                },
                "🕐 وقت التنفيذ": time.strftime("%Y-%m-%d %H:%M:%S"),
                "✅ الحالة": "اكتمل التنفيذ بنجاح" if success_requests > 0 else "❌ فشل الكل"
            }

            # إعادة المحاولة إذا نسبة النجاح أقل من 40% وإذا لم نتجاوز عدد المحاولات
            if success_rate < 40 and attempt < MAX_RETRIES:
                attempt += 1
                await asyncio.sleep(RETRY_WAIT)
                continue
            else:
                break

        return final_stats

    final_result = asyncio.run(process_all())
    return jsonify(final_result)

# --------------------------------------------

@app.route('/')
def home():
    return jsonify({
        "status": "نشط ✅",
        "endpoint": "/SPM?uid=123456789",
        "وصف": "يُرسل طلبات صداقة من كل الحسابات الموجودة في a.json إلى UID الهدف.",
        "⚙️ مبرمج": "t.me/danger_ff_like"
    })

# --------------------------------------------

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)