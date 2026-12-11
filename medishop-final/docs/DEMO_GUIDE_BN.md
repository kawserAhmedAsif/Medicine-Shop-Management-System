# ডেমো গাইড (স্যারকে দেখানোর জন্য)

## শুরু করা
1. `START_DEMO.bat` ডাবল ক্লিক করুন (প্রথমবার ১-২ মিনিট লাগবে)।
2. ব্রাউজার নিজে খুলবে: http://127.0.0.1:5000
3. লগইনের নাম ও পাসওয়ার্ড `DEMO_LOGIN.txt` ফাইলে আছে।
4. বন্ধ করতে কালো টার্মিনাল উইন্ডো বন্ধ করুন।

## দেখানোর ক্রম (৫-৭ মিনিট)
| ধাপ | কে লগইন | কী করবেন | কী বলবেন |
|---|---|---|---|
| ১ | joachim (manager) | Dashboard | Low stock, expired, near-expiry alert আসল ডেটা থেকে আসে |
| ২ | joachim | Medicines → Amoxicillin | একই ওষুধের দুটি ব্যাচ, একটির মেয়াদ শেষ (লাল) |
| ৩ | esha (staff) | New sale → Paracetamol ১৫টি | আগে ১০টি P-A থেকে, বাকি ৫টি P-B থেকে (FEFO) |
| ৪ | esha | Invoice → Print | ব্যাচ নম্বর ও মেয়াদ ইনভয়েসে থাকে |
| ৫ | esha | Amoxicillin ১০টি বিক্রির চেষ্টা | মেয়াদ শেষ ব্যাচ বিক্রি হয় না, বার্তা আসে |
| ৬ | esha | ব্রাউজারে /suppliers খুলুন | Access denied: role সার্ভারে যাচাই হয় |
| ৭ | joachim | Purchases → New purchase | ক্রয় করলে স্টক বাড়ে, Stock history-তে লেখা থাকে |
| ৮ | joachim | Reports | Daily/monthly sales, inventory, expiry |
| ৯ | kawser (admin) | Users, Activity log | কে কখন কী করেছে সব রেকর্ড |

## স্যার প্রশ্ন করলে
- **FEFO কী?** যে ব্যাচের মেয়াদ আগে শেষ হবে সেটা আগে বিক্রি হয় (`app/services.py`, `create_sale`)।
- **বিক্রি মাঝপথে ব্যর্থ হলে?** একটি transaction, তাই কিছুই সেভ হয় না।
- **ডেটা কোথায়?** `instance/medishop.db` (SQLite)।
- **পাসওয়ার্ড কীভাবে রাখা হয়?** scrypt হ্যাশ করে, আসল পাসওয়ার্ড জমা থাকে না।
- **টেস্ট?** `python -m unittest discover -s tests -t . -v` (৪৩টি)।
