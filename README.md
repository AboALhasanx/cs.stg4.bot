# CS Stage 4 Telegram Bot

بوت المرحلة الرابعة لعلوم الحاسوب. يحافظ على القوائم والنصوص الحالية، ويحوّل المنشورات من القنوات المحددة. الكود Python؛ مسار Vercel للإنتاج Webhook، و`polling.py` للتشغيل المحلي/التطوير فقط.

## المتطلبات والتشغيل المحلي

Python 3.12 موصى به.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

املأ `.env` محلياً بالقيم الصحيحة. لا تضع أسراراً في Git أو السجلات. شغّل الاختبارات:

```powershell
python -X utf8 -W ignore -m pytest -q --cov=csbot
```

`polling.py` يشغّل Long Polling للتطوير فقط. استخدم بوت اختبار منفصل؛ لا تشغّله بتوكن البوت الإنتاجي ما دام Webhook الإنتاج مربوطاً.

## إعدادات البيئة

| المتغير | مطلوب؟ | الاستخدام |
|---|---|---|
| `BOT_TOKEN` | نعم | توكن البوت |
| `ADMIN_ID` | نعم | حساب استقبال تقييمات البوت |
| `CS_STG4_CHANNEL_ID` | نعم | معرّف قناة `cs_stg4` |
| `CS_STG4_ONEFILE_CHANNEL_ID` | نعم | معرّف قناة `cs_stg4_onefile` |
| `CS_STG4_DELETED_CHANNEL_ID` | نعم | معرّف قناة المحتوى القديم |
| `CS_APPS_CHANNEL_ID` | نعم | معرّف قناة التطبيقات |
| `TELEGRAM_WEBHOOK_SECRET` | عند تفعيل Webhook | سر Telegram المكوّن من أحرف/أرقام/`_`/`-` |
| `LOG_CHANNEL_ID` | لا | اختياري؛ الافتراضي 0 |
| `MEMBERSHIP_CACHE_TTL` | لا | مدة Cache الإيجابي بالثواني؛ الافتراضي 60، و0 يعطّله |
| `BOT_DATA_DIR` | لا | مسار البيانات؛ الافتراضي مجلد `data/` |
| `TELEGRAM_PROXY_URL` | لا | اختياري للتطوير المحلي فقط إذا احتجته |
| `FIREBASE_URL` | لا | إعداد قديم اختياري، ليس مطلوباً للتشغيل الحالي |

معرّفات قنوات Telegram غالباً أعداد سالبة، وهذا مقبول. ملف `.env.example` يحتوي placeholders فقط؛ لا ترفع `.env`.

## البيانات

- `data/catalog.json`: القوائم، النصوص، الأوامر وعرض المواد.
- `data/terms_btn2cmd.json`: ربط نص الزر بالأمر.
- `data/terms_cmd2values.json`: ربط الأمر بمعرّفات المنشورات.

قيم `null` تعني أن المحتوى غير متوفر بعد وتُعرض للمستخدم رسالة مناسبة. التحقق الحالي سليم (0 أخطاء) مع 5 تحذيرات بيانات قديمة: 3 أزرار غير ظاهرة في القوائم الحالية وأمران غير مربوطين بزر. لم تُحذف هذه الروابط ولم تُخترع معرّفات منشورات.

التوجيه الحالي يحافظ على أزرار Reply Keyboard ونصوصها؛ لذلك ما زال يستقبل نص الزر كما هو. التحويل إلى `callback_data` يحتاج Inline Keyboard ويغيّر نوع الواجهة، فمو جزء من هذا الإصلاح.

## Vercel Webhook

الإعداد موجود في `app.py` و`vercel.json`. Python Flask يعمل كـ WSGI app؛ التطبيق يتحقق من `X-Telegram-Bot-Api-Secret-Token` ويعالج التحديث قبل الرد. مسارات الفحص: `/health` و`/api/health`. مسار استقبال Telegram: `/webhook`.

قبل أي نشر:

1. ثبّت متغيرات البيئة أعلاه في مشروع Vercel، خصوصاً التوكن والـ Secret، من دون إرسالها في المحادثة أو حفظها في Git.
2. نفّذ Preview deployment واختبره ببوت اختبار منفصل.
3. تأكد من وصول Vercel إلى Telegram API ومن صلاحيات البوت ووجود المنشورات.
4. لا تربط Webhook البوت الأصلي ولا تنشر إلى Production إلا بموافقة صريحة.

حدود الخطة المجانية والاستخدام تتغير؛ راجع [Vercel Functions limits](https://vercel.com/docs/functions/limitations) و[usage and pricing](https://vercel.com/docs/functions/usage-and-pricing) قبل النشر. القياسات الموجودة محلية بمحاكاة API وليست قياسات Vercel أو Telegram الحقيقية.

## الاختبارات والقياسات

- الاختبارات تستخدم Telegram mock ولا ترسل رسائل حقيقية.
- تقرير الأداء: `reports/PERFORMANCE.md` والبيانات الخام `reports/benchmark.json`.
- تقرير المقاييس البرمجية: `reports/METRICS.md` والبيانات الخام `reports/metrics.json`.
- إعادة توليد Benchmark: `python -X utf8 -W ignore scripts/benchmark.py`.
- إعادة توليد المقاييس: `python -X utf8 -W ignore scripts/metrics.py`.

الـ Benchmark يفصل زمن المعالجة المحلي عن زمن end-to-end المحاكى. زمن API في التقرير افتراضي ثابت قدره 10ms لكل نداء mock؛ لا يمثّل Telegram الحقيقي. فحص الاشتراك صار يحمي تحويل الملفات، لذلك زاد عدد طلبات Scenario التحويل مقارنة بالنسخة القديمة التي لم تكن تحمي هذا المسار.

## Rollback

لا تغيّر Webhook الإنتاج أثناء الاختبار. عند الانتقال للإنتاج، احتفظ برابط/معرّف آخر Deployment عامل، ولا تحذف إعداداته. إذا فشل الجديد: أعد Vercel إلى آخر Deployment عامل من لوحة Deployments، ثم أعد ربط Webhook القديم فقط بعد التأكد من أن النسخة السابقة هي المقصودة. لا تشغّل polling بالتوازي مع Webhook. لا تستخدم `deleteWebhook` أو تغيّر إعدادات البوت أثناء التطوير.

## الملفات المهمة

- `csbot/`: الإعداد، التحقق من البيانات، العضوية، التوجيه، السجلات والـ Webhook.
- `tests/`: اختبارات الوحدة والتكامل باستخدام Mock.
- `baseline/`: ملفات النسخة القديمة المحفوظة للمقارنة.
- `AUDIT.md`: نتائج المراجعة الأولية والقيود.
