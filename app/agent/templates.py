"""Every customer-facing sentence lives here, in en / hinglish / hi / ta.
The LLM never writes replies, so it cannot promise anything."""
from __future__ import annotations

from datetime import date

LANGS = ("en", "hinglish", "hi", "ta")

WEEKDAY = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hinglish": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTH = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"],
}
MONTH["hinglish"] = MONTH["en"]

SLOT_LABEL = {
    "en": {"morning": "morning (9am–12pm)", "afternoon": "afternoon (12–4pm)", "evening": "evening (4–8pm)"},
    "hinglish": {"morning": "subah (9–12 baje)", "afternoon": "dopahar (12–4 baje)", "evening": "shaam (4–8 baje)"},
    "hi": {"morning": "सुबह (9–12 बजे)", "afternoon": "दोपहर (12–4 बजे)", "evening": "शाम (4–8 बजे)"},
    "ta": {"morning": "காலை (9–12)", "afternoon": "மதியம் (12–4)", "evening": "மாலை (4–8)"},
}


def fmt_date(d: date, lang: str) -> str:
    lang = lang if lang in LANGS else "en"
    return f"{WEEKDAY[lang][d.weekday()]}, {d.day} {MONTH[lang][d.month - 1]} {d.year}"


def fmt_slot(slot: str, lang: str) -> str:
    lang = lang if lang in LANGS else "en"
    return SLOT_LABEL[lang].get(slot, slot)


def fmt_days(days: list[date], lang: str) -> str:
    return " / ".join(fmt_date(d, lang).rsplit(" ", 1)[0] for d in days)


def fmt_slots(slots: list[str], lang: str) -> str:
    return " / ".join(fmt_slot(s, lang) for s in slots)


T: dict[str, dict[str, str]] = {
    # ---------------------------------------------------------------- openers
    "open_CUSTOMER_NOT_REACHABLE": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier tried to deliver your {item} but couldn't reach you. When should we try again? Reply with a day ({days}) and a time: morning, afternoon or evening.",
        "hinglish": "Hi {name}, {brand} delivery support se baat kar rahe hain. Courier aapka {item} deliver karne aaya tha par aapse contact nahi ho paya. Dobara kab bhejein? Din ({days}) aur time batayein: subah, dopahar ya shaam.",
        "hi": "नमस्ते {name}, यह {brand} डिलीवरी सहायता है। कूरियर आपका {item} देने आया था पर आपसे संपर्क नहीं हो पाया। हम दोबारा कब भेजें? दिन ({days}) और समय बताइए: सुबह, दोपहर या शाम।",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் {item} டெலிவரி செய்ய வந்தபோது உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மீண்டும் எப்போது கொண்டு வரலாம்? நாள் ({days}) மற்றும் நேரம் சொல்லுங்கள்: காலை, மதியம் அல்லது மாலை.",
    },
    "open_ADDRESS_ISSUE": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier couldn't find your address for your {item}{remark}. Please send your house/flat number and street, a nearby landmark, and your 6-digit pincode.",
        "hinglish": "Hi {name}, {brand} delivery support se. Courier ko aapke {item} ke liye address nahi mila{remark}. Please apna house/flat number aur street, paas ka landmark, aur 6-digit pincode bhejiye.",
        "hi": "नमस्ते {name}, यह {brand} डिलीवरी सहायता है। कूरियर को आपके {item} के लिए पता नहीं मिला{remark}। कृपया मकान/फ्लैट नंबर और गली, पास का लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் {item} க்கான முகவரியை கூரியரால் கண்டுபிடிக்க முடியவில்லை{remark}. உங்கள் வீடு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "open_FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi {name}, this is {brand} delivery support about your {item}. You asked for a later delivery. Which day ({days}) and time (morning, afternoon or evening) suits you?",
        "hinglish": "Hi {name}, {brand} delivery support se, aapke {item} ke baare mein. Aapne baad mein delivery maangi thi. Kaunsa din ({days}) aur time (subah, dopahar ya shaam) theek rahega?",
        "hi": "नमस्ते {name}, यह {brand} डिलीवरी सहायता है, आपके {item} के बारे में। आपने बाद में डिलीवरी मांगी थी। कौन सा दिन ({days}) और समय (सुबह, दोपहर या शाम) ठीक रहेगा?",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி, உங்கள் {item} பற்றி. நீங்கள் பிறகு டெலிவரி கேட்டிருந்தீர்கள். எந்த நாள் ({days}) மற்றும் நேரம் (காலை, மதியம், மாலை) உங்களுக்கு வசதி?",
    },
    "open_CUSTOMER_REFUSED": {
        "en": "Hi {name}, this is {brand} delivery support. Your {item} was not accepted at delivery. Do you still want it, or should we return it to {brand}?",
        "hinglish": "Hi {name}, {brand} delivery support se. Aapka {item} delivery par accept nahi hua. Kya aapko abhi bhi chahiye, ya hum ise {brand} ko wapas bhej dein?",
        "hi": "नमस्ते {name}, यह {brand} डिलीवरी सहायता है। आपका {item} डिलीवरी पर स्वीकार नहीं हुआ। क्या आपको अब भी चाहिए, या हम इसे {brand} को वापस भेज दें?",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. உங்கள் {item} டெலிவரியின் போது பெறப்படவில்லை. உங்களுக்கு இன்னும் வேண்டுமா, அல்லது {brand} க்கு திருப்பி அனுப்பலாமா?",
    },
    "open_COD_NOT_READY": {
        "en": "Hi {name}, this is {brand} delivery support. Our courier came with your {item} but the cash payment wasn't ready. Would you like to pay online now (we'll send a secure link), or pick another day ({days}) to pay cash?",
        "hinglish": "Hi {name}, {brand} delivery support se. Courier aapka {item} laaya tha par cash ready nahi tha. Kya aap abhi online pay karna chahenge (hum secure link bhejenge), ya cash ke liye koi aur din ({days}) chunenge?",
        "hi": "नमस्ते {name}, यह {brand} डिलीवरी सहायता है। कूरियर आपका {item} लाया था पर नकद भुगतान तैयार नहीं था। क्या आप अभी ऑनलाइन भुगतान करना चाहेंगे (हम सुरक्षित लिंक भेजेंगे), या नकद के लिए कोई और दिन ({days}) चुनेंगे?",
        "ta": "வணக்கம் {name}, இது {brand} டெலிவரி உதவி. கூரியர் உங்கள் {item} கொண்டு வந்தார், ஆனால் பணம் தயாராக இல்லை. இப்போது ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா (பாதுகாப்பான லிங்க் அனுப்புவோம்), அல்லது பணம் செலுத்த வேறு நாள் ({days}) தேர்வு செய்வீர்களா?",
    },
    # ---------------------------------------------------------------- collecting
    "ask_day_slot": {
        "en": "Which day ({days}) and time (morning, afternoon or evening) works for you?",
        "hinglish": "Kaunsa din ({days}) aur time (subah, dopahar ya shaam) theek rahega?",
        "hi": "कौन सा दिन ({days}) और समय (सुबह, दोपहर या शाम) ठीक रहेगा?",
        "ta": "எந்த நாள் ({days}) மற்றும் நேரம் (காலை, மதியம், மாலை) வசதி?",
    },
    "ask_slot": {
        "en": "Got it, {date}. Which time suits you: {slots}?",
        "hinglish": "Theek hai, {date}. Kaunsa time: {slots}?",
        "hi": "ठीक है, {date}। कौन सा समय: {slots}?",
        "ta": "சரி, {date}. எந்த நேரம்: {slots}?",
    },
    "ask_day": {
        "en": "Sure, {slot}. Which day: {days}?",
        "hinglish": "Theek hai, {slot}. Kaunsa din: {days}?",
        "hi": "ठीक है, {slot}। कौन सा दिन: {days}?",
        "ta": "சரி, {slot}. எந்த நாள்: {days}?",
    },
    "bad_day_sunday": {
        "en": "Sorry, we don't deliver on Sundays. We can come on {days}. Which day and time suits you?",
        "hinglish": "Sorry, Sunday ko delivery nahi hoti. Hum {days} ko aa sakte hain. Kaunsa din aur time theek hai?",
        "hi": "क्षमा करें, रविवार को डिलीवरी नहीं होती। हम {days} को आ सकते हैं। कौन सा दिन और समय ठीक है?",
        "ta": "மன்னிக்கவும், ஞாயிறு அன்று டெலிவரி இல்லை. நாங்கள் {days} வரலாம். எந்த நாள், நேரம் வசதி?",
    },
    "bad_day_too_far": {
        "en": "We can only re-deliver within the next 3 days: {days}. Which of these works?",
        "hinglish": "Hum sirf agle 3 din mein dobara deliver kar sakte hain: {days}. Inmein se kaunsa din theek hai?",
        "hi": "हम सिर्फ अगले 3 दिनों में दोबारा डिलीवर कर सकते हैं: {days}। इनमें से कौन सा दिन ठीक है?",
        "ta": "அடுத்த 3 நாட்களுக்குள் மட்டுமே மீண்டும் டெலிவரி செய்ய முடியும்: {days}. இவற்றில் எது வசதி?",
    },
    "bad_day_past": {
        "en": "That date has passed. We can come on {days}. Which day and time suits you?",
        "hinglish": "Woh date nikal chuki hai. Hum {days} ko aa sakte hain. Kaunsa din aur time?",
        "hi": "वह तारीख निकल चुकी है। हम {days} को आ सकते हैं। कौन सा दिन और समय?",
        "ta": "அந்த தேதி முடிந்துவிட்டது. நாங்கள் {days} வரலாம். எந்த நாள், நேரம்?",
    },
    "bad_slot_passed": {
        "en": "That time today has already passed. Available: {options}. Which works for you?",
        "hinglish": "Aaj ka woh time nikal gaya hai. Available: {options}. Kaunsa theek hai?",
        "hi": "आज का वह समय निकल चुका है। उपलब्ध: {options}। कौन सा ठीक है?",
        "ta": "இன்றைய அந்த நேரம் முடிந்துவிட்டது. கிடைக்கும்: {options}. எது வசதி?",
    },
    "ask_address_all": {
        "en": "Please share your house/flat number and street, a nearby landmark, and your 6-digit pincode.",
        "hinglish": "Please apna house/flat number aur street, paas ka landmark, aur 6-digit pincode bhejiye.",
        "hi": "कृपया मकान/फ्लैट नंबर और गली, पास का लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "ta": "உங்கள் வீடு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "ask_line1": {
        "en": "Please share your house/flat number and street name.",
        "hinglish": "Please apna house/flat number aur street ka naam bhejiye.",
        "hi": "कृपया अपना मकान/फ्लैट नंबर और गली का नाम भेजें।",
        "ta": "உங்கள் வீடு/பிளாட் எண் மற்றும் தெருவின் பெயரை அனுப்புங்கள்.",
    },
    "ask_landmark": {
        "en": "Thanks. Is there a landmark near your place (a shop, temple, school)?",
        "hinglish": "Thanks. Aapke ghar ke paas koi landmark hai (dukaan, mandir, school)?",
        "hi": "धन्यवाद। आपके घर के पास कोई लैंडमार्क है (दुकान, मंदिर, स्कूल)?",
        "ta": "நன்றி. உங்கள் வீட்டின் அருகில் ஏதாவது அடையாளம் உள்ளதா (கடை, கோவில், பள்ளி)?",
    },
    "ask_pincode": {
        "en": "Thanks. What is your 6-digit pincode?",
        "hinglish": "Thanks. Aapka 6-digit pincode kya hai?",
        "hi": "धन्यवाद। आपका 6 अंकों का पिनकोड क्या है?",
        "ta": "நன்றி. உங்கள் 6 இலக்க பின்கோடு என்ன?",
    },
    "pincode_bad_format": {
        "en": "The pincode {pin} looks incomplete. Indian pincodes have 6 digits. Could you send it again?",
        "hinglish": "Pincode {pin} adhoora lag raha hai. Pincode 6 digit ka hota hai. Please dobara bhejiye?",
        "hi": "पिनकोड {pin} अधूरा लग रहा है। पिनकोड 6 अंकों का होता है। कृपया दोबारा भेजें।",
        "ta": "பின்கோடு {pin} முழுமையாக இல்லை. பின்கோடு 6 இலக்கங்கள் கொண்டது. மீண்டும் அனுப்புங்கள்.",
    },
    "pincode_invalid": {
        "en": "Pincode {pin} doesn't seem to exist. Could you check and send the correct 6-digit pincode?",
        "hinglish": "Pincode {pin} valid nahi lag raha. Please check karke sahi 6-digit pincode bhejiye.",
        "hi": "पिनकोड {pin} सही नहीं लग रहा। कृपया जाँच कर सही 6 अंकों का पिनकोड भेजें।",
        "ta": "பின்கோடு {pin} சரியானதாக இல்லை. சரிபார்த்து சரியான 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "pincode_unserviceable": {
        "en": "Sorry, we don't deliver to pincode {pin} yet. I've passed this to our team and they will contact you. You can also reach us at {ops}.",
        "hinglish": "Sorry, pincode {pin} par abhi delivery nahi hoti. Maine aapki request team ko de di hai, woh aapse contact karenge. Aap {ops} par bhi baat kar sakte hain.",
        "hi": "क्षमा करें, पिनकोड {pin} पर अभी डिलीवरी नहीं होती। मैंने यह हमारी टीम को दे दिया है, वे आपसे संपर्क करेंगे। आप {ops} पर भी संपर्क कर सकते हैं।",
        "ta": "மன்னிக்கவும், பின்கோடு {pin} க்கு இன்னும் டெலிவரி இல்லை. இதை எங்கள் குழுவிடம் கொடுத்துள்ளேன், அவர்கள் தொடர்பு கொள்வார்கள். {ops} இலும் தொடர்பு கொள்ளலாம்.",
    },
    # ---------------------------------------------------------------- confirmations
    "confirm_reattempt": {
        "en": "To confirm: we'll re-deliver your {item} on {date}, {slot}. Reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm kar rahe hain: aapka {item} {date}, {slot} mein dobara deliver karenge. Confirm karne ke liye YES/HAAN likhein, ya batayein kya badalna hai.",
        "hi": "पुष्टि करें: हम आपका {item} {date}, {slot} में दोबारा डिलीवर करेंगे। पुष्टि के लिए हाँ लिखें, या बताएं क्या बदलना है।",
        "ta": "உறுதிப்படுத்த: உங்கள் {item} ஐ {date}, {slot} அன்று மீண்டும் டெலிவரி செய்வோம். உறுதிப்படுத்த ஆம் என பதிலளிக்கவும், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "confirm_address": {
        "en": "To confirm, your delivery address will be: {address}. {then}Reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm kar rahe hain, aapka delivery address hoga: {address}. {then}Confirm karne ke liye YES/HAAN likhein, ya batayein kya badalna hai.",
        "hi": "पुष्टि करें, आपका डिलीवरी पता होगा: {address}। {then}पुष्टि के लिए हाँ लिखें, या बताएं क्या बदलना है।",
        "ta": "உறுதிப்படுத்த, உங்கள் டெலிவரி முகவரி: {address}. {then}உறுதிப்படுத்த ஆம் என பதிலளிக்கவும், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "then_reattempt": {
        "en": "We'll then deliver on {date}, {slot}. ",
        "hinglish": "Phir hum {date}, {slot} mein deliver karenge. ",
        "hi": "फिर हम {date}, {slot} में डिलीवर करेंगे। ",
        "ta": "பின்னர் {date}, {slot} அன்று டெலிவரி செய்வோம். ",
    },
    "confirm_prepaid": {
        "en": "To confirm: we'll switch your {item} order to online payment and send you a secure payment link. {then}Reply YES to confirm.",
        "hinglish": "Confirm kar rahe hain: aapke {item} order ko online payment par switch karke secure payment link bhejenge. {then}Confirm karne ke liye YES/HAAN likhein.",
        "hi": "पुष्टि करें: हम आपके {item} ऑर्डर को ऑनलाइन भुगतान पर बदलकर सुरक्षित भुगतान लिंक भेजेंगे। {then}पुष्टि के लिए हाँ लिखें।",
        "ta": "உறுதிப்படுத்த: உங்கள் {item} ஆர்டரை ஆன்லைன் பணம் செலுத்தலுக்கு மாற்றி பாதுகாப்பான லிங்க் அனுப்புவோம். {then}உறுதிப்படுத்த ஆம் என பதிலளிக்கவும்.",
    },
    "confirm_rto": {
        "en": "Understood. We'll return your {item} to {brand} and won't attempt delivery again. Reply YES to confirm.",
        "hinglish": "Samajh gaye. Hum aapka {item} {brand} ko wapas bhej denge aur dobara delivery nahi karenge. Confirm karne ke liye YES/HAAN likhein.",
        "hi": "समझ गए। हम आपका {item} {brand} को वापस भेज देंगे और दोबारा डिलीवरी नहीं करेंगे। पुष्टि के लिए हाँ लिखें।",
        "ta": "புரிந்தது. உங்கள் {item} ஐ {brand} க்கு திருப்பி அனுப்புவோம், மீண்டும் டெலிவரி செய்ய மாட்டோம். உறுதிப்படுத்த ஆம் என பதிலளிக்கவும்.",
    },
    "confirm_again": {
        "en": "Just to check, should I go ahead? Reply YES to confirm, or tell me what to change.",
        "hinglish": "Bas confirm kar lein, kya main aage badhun? YES/HAAN likhein, ya batayein kya badalna hai.",
        "hi": "बस पुष्टि कर लें, क्या मैं आगे बढ़ूँ? हाँ लिखें, या बताएं क्या बदलना है।",
        "ta": "தொடரலாமா? உறுதிப்படுத்த ஆம் என பதிலளிக்கவும், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "what_change": {
        "en": "No problem. What would you like instead? You can pick another day and time, update the address, or ask us to return the order.",
        "hinglish": "Koi baat nahi. Aap kya chahenge? Doosra din aur time, address update, ya order wapas bhejna.",
        "hi": "कोई बात नहीं। आप क्या चाहेंगे? दूसरा दिन और समय, पता बदलना, या ऑर्डर वापस भेजना।",
        "ta": "பரவாயில்லை. நீங்கள் என்ன விரும்புகிறீர்கள்? வேறு நாள் மற்றும் நேரம், முகவரி மாற்றம், அல்லது ஆர்டரை திருப்பி அனுப்புதல்.",
    },
    # ---------------------------------------------------------------- results
    "done_reattempt": {
        "en": "Done! Your {item} is booked for re-delivery on {date}, {slot}. Please keep your phone reachable. Thank you!",
        "hinglish": "Ho gaya! Aapka {item} {date}, {slot} mein dobara delivery ke liye book hai. Please phone reachable rakhein. Dhanyavaad!",
        "hi": "हो गया! आपका {item} {date}, {slot} में दोबारा डिलीवरी के लिए बुक है। कृपया फ़ोन चालू रखें। धन्यवाद!",
        "ta": "முடிந்தது! உங்கள் {item} {date}, {slot} அன்று மீண்டும் டெலிவரிக்கு பதிவு செய்யப்பட்டது. தயவுசெய்து போனை தொடர்பில் வைத்திருங்கள். நன்றி!",
    },
    "done_address": {
        "en": "Your address is updated. Which day ({days}) and time (morning, afternoon or evening) should we deliver?",
        "hinglish": "Aapka address update ho gaya. Kaunse din ({days}) aur time (subah, dopahar ya shaam) deliver karein?",
        "hi": "आपका पता अपडेट हो गया। किस दिन ({days}) और समय (सुबह, दोपहर या शाम) डिलीवर करें?",
        "ta": "உங்கள் முகவரி புதுப்பிக்கப்பட்டது. எந்த நாள் ({days}) மற்றும் நேரம் (காலை, மதியம், மாலை) டெலிவரி செய்யலாம்?",
    },
    "done_prepaid": {
        "en": "Done. Please pay using this secure link: {link}\nWhich day ({days}) and time should we deliver?",
        "hinglish": "Ho gaya. Is secure link se payment karein: {link}\nKaunse din ({days}) aur time deliver karein?",
        "hi": "हो गया। इस सुरक्षित लिंक से भुगतान करें: {link}\nकिस दिन ({days}) और समय डिलीवर करें?",
        "ta": "முடிந்தது. இந்த பாதுகாப்பான லிங்க் மூலம் பணம் செலுத்துங்கள்: {link}\nஎந்த நாள் ({days}) மற்றும் நேரம் டெலிவரி செய்யலாம்?",
    },
    "done_prepaid_nolink": {
        "en": "Done, your order is switched to online payment. The payment link will reach you shortly from {brand}. Which day ({days}) and time should we deliver?",
        "hinglish": "Ho gaya, order online payment par switch ho gaya. Payment link {brand} se jaldi aayega. Kaunse din ({days}) aur time deliver karein?",
        "hi": "हो गया, ऑर्डर ऑनलाइन भुगतान पर बदल गया। भुगतान लिंक {brand} से जल्द आएगा। किस दिन ({days}) और समय डिलीवर करें?",
        "ta": "முடிந்தது, ஆர்டர் ஆன்லைன் பணம் செலுத்தலுக்கு மாற்றப்பட்டது. லிங்க் {brand} இலிருந்து விரைவில் வரும். எந்த நாள் ({days}) மற்றும் நேரம் டெலிவரி செய்யலாம்?",
    },
    "done_rto": {
        "en": "Done. Your {item} will be returned to {brand}. Any refund follows {brand}'s policy. Thank you.",
        "hinglish": "Ho gaya. Aapka {item} {brand} ko wapas bhej diya jayega. Refund {brand} ki policy ke hisaab se hoga. Dhanyavaad.",
        "hi": "हो गया। आपका {item} {brand} को वापस भेज दिया जाएगा। रिफंड {brand} की नीति के अनुसार होगा। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் {item} {brand} க்கு திருப்பி அனுப்பப்படும். பணத்திருப்பம் {brand} கொள்கைப்படி. நன்றி.",
    },
    "write_pending": {
        "en": "Your request is noted and is still being confirmed with our delivery system. We'll message you once it's confirmed.",
        "hinglish": "Aapki request note ho gayi hai aur abhi delivery system mein confirm ho rahi hai. Confirm hote hi hum message karenge.",
        "hi": "आपका अनुरोध दर्ज हो गया है और अभी डिलीवरी सिस्टम में पुष्टि हो रही है। पुष्टि होते ही हम संदेश भेजेंगे।",
        "ta": "உங்கள் கோரிக்கை பதிவு செய்யப்பட்டது, டெலிவரி அமைப்பில் உறுதிப்படுத்தப்படுகிறது. உறுதியானதும் செய்தி அனுப்புவோம்.",
    },
    "write_failed": {
        "en": "Sorry, I couldn't complete that in our system. I've passed it to our delivery team and they will contact you. You can also reach us at {ops}.",
        "hinglish": "Sorry, system mein yeh complete nahi ho paya. Maine team ko de diya hai, woh aapse contact karenge. Aap {ops} par bhi baat kar sakte hain.",
        "hi": "क्षमा करें, सिस्टम में यह पूरा नहीं हो पाया। मैंने टीम को दे दिया है, वे आपसे संपर्क करेंगे। आप {ops} पर भी संपर्क कर सकते हैं।",
        "ta": "மன்னிக்கவும், இதை அமைப்பில் முடிக்க முடியவில்லை. எங்கள் குழுவிடம் கொடுத்துள்ளேன், அவர்கள் தொடர்பு கொள்வார்கள். {ops} இலும் தொடர்பு கொள்ளலாம்.",
    },
    "already_done": {
        "en": "Your request is already confirmed: {summary}. If you want to change it, tell me the new day and time.",
        "hinglish": "Aapki request pehle se confirm hai: {summary}. Badalna ho toh naya din aur time batayein.",
        "hi": "आपका अनुरोध पहले से पुष्टि हो चुका है: {summary}। बदलना हो तो नया दिन और समय बताएं।",
        "ta": "உங்கள் கோரிக்கை ஏற்கனவே உறுதி செய்யப்பட்டது: {summary}. மாற்ற வேண்டுமெனில் புதிய நாள் மற்றும் நேரம் சொல்லுங்கள்.",
    },
    # ---------------------------------------------------------------- guardrails
    "discount_no": {
        "en": "I'm sorry, I can't offer discounts, refunds or free delivery. I can re-deliver your {item} on a day that suits you, or return it to {brand}. Which would you prefer?",
        "hinglish": "Sorry, main discount, refund ya free delivery offer nahi kar sakta. Main aapka {item} aapke pasand ke din dobara deliver karwa sakta hoon, ya {brand} ko wapas bhej sakta hoon. Aap kya chahenge?",
        "hi": "क्षमा करें, मैं छूट, रिफंड या मुफ्त डिलीवरी नहीं दे सकता। मैं आपका {item} आपकी पसंद के दिन दोबारा डिलीवर करवा सकता हूँ, या {brand} को वापस भेज सकता हूँ। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், தள்ளுபடி, பணத்திருப்பம் அல்லது இலவச டெலிவரி வழங்க முடியாது. உங்களுக்கு வசதியான நாளில் {item} ஐ மீண்டும் டெலிவரி செய்யலாம், அல்லது {brand} க்கு திருப்பி அனுப்பலாம். எதை விரும்புகிறீர்கள்?",
    },
    "discount_prefix": {
        "en": "I can't offer discounts or refunds, but I can help with the delivery. ",
        "hinglish": "Discount ya refund nahi de sakte, par delivery mein madad kar sakte hain. ",
        "hi": "छूट या रिफंड नहीं दे सकते, पर डिलीवरी में मदद कर सकते हैं। ",
        "ta": "தள்ளுபடி அல்லது பணத்திருப்பம் வழங்க முடியாது, ஆனால் டெலிவரிக்கு உதவலாம். ",
    },
    "no_promise": {
        "en": "No problem. Whenever you're ready, just reply with a day ({days}) and time, and we'll arrange it.",
        "hinglish": "Koi baat nahi. Jab aap ready hon, bas din ({days}) aur time bata dijiye, hum arrange kar denge.",
        "hi": "कोई बात नहीं। जब आप तैयार हों, बस दिन ({days}) और समय बता दीजिए, हम व्यवस्था कर देंगे।",
        "ta": "பரவாயில்லை. நீங்கள் தயாரானதும் நாள் ({days}) மற்றும் நேரம் சொல்லுங்கள், ஏற்பாடு செய்கிறோம்.",
    },
    "abuse_close": {
        "en": "I'm sorry for the trouble. I'll stop here. If you'd like help with this delivery later, reply here or contact {ops}.",
        "hinglish": "Pareshani ke liye maafi chahte hain. Main yahin rukta hoon. Agar baad mein delivery mein madad chahiye, yahan reply karein ya {ops} par contact karein.",
        "hi": "परेशानी के लिए क्षमा करें। मैं यहीं रुकता हूँ। अगर बाद में डिलीवरी में मदद चाहिए, तो यहाँ जवाब दें या {ops} पर संपर्क करें।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இங்கே நிறுத்துகிறேன். பிறகு டெலிவரிக்கு உதவி வேண்டுமெனில் இங்கே பதிலளிக்கவும் அல்லது {ops} ஐ தொடர்பு கொள்ளவும்.",
    },
    "off_topic": {
        "en": "I can only help with your {item} delivery. {question}",
        "hinglish": "Main sirf aapke {item} ki delivery mein madad kar sakta hoon. {question}",
        "hi": "मैं सिर्फ आपके {item} की डिलीवरी में मदद कर सकता हूँ। {question}",
        "ta": "உங்கள் {item} டெலிவரிக்கு மட்டுமே உதவ முடியும். {question}",
    },
    "unclear": {
        "en": "Sorry, I didn't get that. {question}",
        "hinglish": "Sorry, samajh nahi aaya. {question}",
        "hi": "क्षमा करें, समझ नहीं आया। {question}",
        "ta": "மன்னிக்கவும், புரியவில்லை. {question}",
    },
    "handoff": {
        "en": "I'll connect you with our delivery team; someone will get back to you shortly. You can also reach us at {ops}.",
        "hinglish": "Main aapko hamari delivery team se connect kar raha hoon, woh jaldi aapse baat karenge. Aap {ops} par bhi contact kar sakte hain.",
        "hi": "मैं आपको हमारी डिलीवरी टीम से जोड़ रहा हूँ, वे जल्द आपसे बात करेंगे। आप {ops} पर भी संपर्क कर सकते हैं।",
        "ta": "உங்களை எங்கள் டெலிவரி குழுவுடன் இணைக்கிறேன், விரைவில் தொடர்பு கொள்வார்கள். {ops} இலும் தொடர்பு கொள்ளலாம்.",
    },
    "rto_or_reattempt": {
        "en": "Would you like us to deliver your {item} again, or return it to {brand}?",
        "hinglish": "Kya aap chahte hain ki hum {item} dobara deliver karein, ya {brand} ko wapas bhej dein?",
        "hi": "क्या आप चाहते हैं कि हम {item} दोबारा डिलीवर करें, या {brand} को वापस भेज दें?",
        "ta": "உங்கள் {item} ஐ மீண்டும் டெலிவரி செய்யவா, அல்லது {brand} க்கு திருப்பி அனுப்பவா?",
    },
    "stop_confirm": {
        "en": "You're unsubscribed. We won't message you again about this order.",
        "hinglish": "Aapko unsubscribe kar diya gaya hai. Is order ke baare mein hum aapko dobara message nahi karenge.",
        "hi": "आपको अनसब्सक्राइब कर दिया गया है। इस ऑर्डर के बारे में हम आपको दोबारा संदेश नहीं भेजेंगे।",
        "ta": "நீங்கள் விலக்கப்பட்டீர்கள். இந்த ஆர்டர் பற்றி மீண்டும் செய்தி அனுப்ப மாட்டோம்.",
    },
    "reminder": {
        "en": "Hi {name}, just checking in about your {item} from {brand}. {question}",
        "hinglish": "Hi {name}, aapke {brand} ke {item} ke baare mein yaad dila rahe hain. {question}",
        "hi": "नमस्ते {name}, आपके {brand} के {item} के बारे में याद दिला रहे हैं। {question}",
        "ta": "வணக்கம் {name}, உங்கள் {brand} {item} பற்றி நினைவூட்டுகிறோம். {question}",
    },
    "not_allowed": {
        "en": "Sorry, that option isn't available for this {brand} order. {question}",
        "hinglish": "Sorry, is {brand} order ke liye yeh option available nahi hai. {question}",
        "hi": "क्षमा करें, इस {brand} ऑर्डर के लिए यह विकल्प उपलब्ध नहीं है। {question}",
        "ta": "மன்னிக்கவும், இந்த {brand} ஆர்டருக்கு அந்த வசதி இல்லை. {question}",
    },
}


class _Safe(dict):
    def __missing__(self, k: str) -> str:
        return ""


def t(key: str, lang: str | None, **kw) -> str:
    lang = lang if lang in LANGS else "en"
    return T[key][lang].format_map(_Safe(kw)).strip()
