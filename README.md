<div align="center">

<a href="https://huggingface.co/hammseda"><img src="https://huggingface.co/front/assets/huggingface_logo-noborder.svg" alt="Hugging Face" width="96"></a>

# هم‌صدا (Hammseda)

**دیتاست باز گفتار فارسی‌ـ‌انگلیسی، با صدای خود ما**

[![Website](https://img.shields.io/badge/website-hammseda.ir-0A7E5C)](https://hammseda.ir)
[![Hugging Face](https://img.shields.io/badge/Hugging%20Face-hammseda-FFD21E?logo=huggingface&logoColor=000)](https://huggingface.co/hammseda)
[![Telegram](https://img.shields.io/badge/Telegram-@hammseda__bot-26A5E4?logo=telegram&logoColor=fff)](https://t.me/hammseda_bot)
[![Audio: CC-BY 4.0](https://img.shields.io/badge/audio-CC--BY%204.0-lightgrey)](https://creativecommons.org/licenses/by/4.0/)

</div>

> **EN:** Hammseda crowdsources an open **Persian–English code-switching speech
> dataset**. Contributors read Persian texts full of English workplace and technical terms,
> others validate the recordings, and approved clips are published on
> [Hugging Face](https://huggingface.co/hammseda) for fine-tuning ASR models such as Whisper.

## چرا؟

ما سر کار فارسی و انگلیسی را قاطی می‌کنیم. در واحد مالی می‌گوییم
«invoice این ماه رو approve کردی؟» و در تیم فنی
«باید این PR رو قبل از deploy کردن review کنیم.» مدل‌های تشخیص گفتار دقیقاً همین‌جا
بیشترین اشتباه را دارند، چون دیتاست‌های باز فارسی تقریباً همه فارسی خالص‌اند.
هم‌صدا می‌خواهد دیتایی واقعی و به حجم کافی برای آموزش مدل جمع کند و آزادانه منتشرش کند.

## چطور کمک کنم؟

1. **ضبط کنید:** به [hammseda.ir](https://hammseda.ir) بروید، جمله‌ای را که نشان داده
   می‌شود بخوانید و بفرستید؛ جمله‌ی بعد خودش می‌آید. ده جمله حدود دو دقیقه وقت
   می‌گیرد. بالای صفحه بین جمله‌های **عمومی** و **فنی** انتخاب کنید.
2. **بررسی کنید:** در [صفحه‌ی بررسی](https://hammseda.ir/validate) به ضبط بقیه گوش
   دهید و بگویید درست است یا مشکل دارد.
3. **در تلگرام:** همین کارها را از داخل تلگرام با [@hammseda_bot](https://t.me/hammseda_bot) انجام دهید.

**لازم نیست مهندس باشید.** متن‌های عمومی درباره‌ی جلسه و ایمیل، بودجه و فاکتور،
استخدام، فروش، خرید اینترنتی و حساب‌وکتاب روزمره (درصد، تخفیف، قسط)‌اند و برای خواندنشان هیچ دانش فنی لازم نیست.
متن‌های فنی از حوزه‌های بک‌اند و DevOps، هوش مصنوعی، محصول، امنیت و کار تیمی‌اند. بخشی از
آن‌ها هم ایده‌های کتاب *Software Engineering at Google* را توضیح می‌دهند تا هنگام
ضبط چیزی هم یاد بگیرید.

## حریم خصوصی و رضایت

- **بدون ثبت‌نام و بدون ایمیل.** در تلگرام هم فقط هش شناسه ذخیره می‌شود.
- **رضایت در هر بار مراجعه یک بار** گرفته می‌شود و هر وقت بخواهید می‌توانید آن را بردارید.
- **نام شما فقط اگر بخواهید** در فهرست مشارکت‌کنندگان دیتاست می‌آید.

## دیتاست

ضبط‌های تأییدشده با لایسنس **CC-BY 4.0** روی
[Hugging Face](https://huggingface.co/hammseda) منتشر می‌شوند؛ استفاده‌ی آزاد،
حتی تجاری، با ذکر منبع.

## مشارکت در کد

اجرای محلی، استقرار، معماری، API و راه‌اندازی بات تلگرام در
[راهنمای فنی](docs/development.md) آمده است. برای نوشتن متن‌های جدید،
[راهنمای نوشتن متن‌ها](docs/text-guidelines.md) را ببینید. برنامه‌ی سه ماه آینده در
[نقشه‌ی راه](docs/roadmap.md) است.

## لایسنس‌ها

- کد: [MIT](LICENSE)
- متن‌ها: [CC0 1.0](data/prompts/LICENSE)
- صداها: [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- فونت Vazirmatn: [SIL OFL 1.1](web/fonts/OFL.txt)
