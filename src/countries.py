"""Which country a phone number belongs to, from its calling code. Used by the Dashboard and Contacts.

A campaign lead keeps the country its list says (US, CA, UK, AU...). Everyone else - people who
simply wrote to you - is placed by the number itself. The app calls the United Kingdom "UK".
"""

from __future__ import annotations

# calling code -> country. The longest matching code wins (+1 242 is not +1).
_DIAL = {
    "1": "US", "7": "RU", "20": "EG", "27": "ZA", "30": "GR", "31": "NL", "32": "BE", "33": "FR", "34": "ES",
    "36": "HU", "39": "IT", "40": "RO", "41": "CH", "43": "AT", "44": "UK", "45": "DK", "46": "SE", "47": "NO",
    "48": "PL", "49": "DE", "51": "PE", "52": "MX", "53": "CU", "54": "AR", "55": "BR", "56": "CL", "57": "CO",
    "58": "VE", "60": "MY", "61": "AU", "62": "ID", "63": "PH", "64": "NZ", "65": "SG", "66": "TH", "81": "JP",
    "82": "KR", "84": "VN", "86": "CN", "90": "TR", "91": "IN", "92": "PK", "93": "AF", "94": "LK", "95": "MM",
    "98": "IR", "211": "SS", "212": "MA", "213": "DZ", "216": "TN", "218": "LY", "220": "GM", "221": "SN",
    "222": "MR", "223": "ML", "224": "GN", "225": "CI", "226": "BF", "227": "NE", "228": "TG", "229": "BJ",
    "230": "MU", "231": "LR", "232": "SL", "233": "GH", "234": "NG", "235": "TD", "236": "CF", "237": "CM",
    "238": "CV", "239": "ST", "240": "GQ", "241": "GA", "242": "CG", "243": "CD", "244": "AO", "245": "GW",
    "248": "SC", "249": "SD", "250": "RW", "251": "ET", "252": "SO", "253": "DJ", "254": "KE", "255": "TZ",
    "256": "UG", "257": "BI", "258": "MZ", "260": "ZM", "261": "MG", "262": "RE", "263": "ZW", "264": "NA",
    "265": "MW", "266": "LS", "267": "BW", "268": "SZ", "269": "KM", "290": "SH", "291": "ER", "297": "AW",
    "298": "FO", "299": "GL", "350": "GI", "351": "PT", "352": "LU", "353": "IE", "354": "IS", "355": "AL",
    "356": "MT", "357": "CY", "358": "FI", "359": "BG", "370": "LT", "371": "LV", "372": "EE", "373": "MD",
    "374": "AM", "375": "BY", "376": "AD", "377": "MC", "378": "SM", "380": "UA", "381": "RS", "382": "ME",
    "383": "XK", "385": "HR", "386": "SI", "387": "BA", "389": "MK", "420": "CZ", "421": "SK", "423": "LI",
    "500": "FK", "501": "BZ", "502": "GT", "503": "SV", "504": "HN", "505": "NI", "506": "CR", "507": "PA",
    "509": "HT", "590": "GP", "591": "BO", "592": "GY", "593": "EC", "594": "GF", "595": "PY", "596": "MQ",
    "597": "SR", "598": "UY", "599": "CW", "670": "TL", "673": "BN", "674": "NR", "675": "PG", "676": "TO",
    "677": "SB", "678": "VU", "679": "FJ", "680": "PW", "685": "WS", "686": "KI", "687": "NC", "688": "TV",
    "689": "PF", "691": "FM", "692": "MH", "850": "KP", "852": "HK", "853": "MO", "855": "KH", "856": "LA",
    "880": "BD", "886": "TW", "960": "MV", "961": "LB", "962": "JO", "963": "SY", "964": "IQ", "965": "KW",
    "966": "SA", "967": "YE", "968": "OM", "970": "PS", "971": "AE", "972": "IL", "973": "BH", "974": "QA",
    "975": "BT", "976": "MN", "977": "NP", "992": "TJ", "993": "TM", "994": "AZ", "995": "GE", "996": "KG",
    "998": "UZ",
}
# +1 is shared: these area codes are not the United States.
_NANP = {
    "204": "CA", "226": "CA", "236": "CA", "249": "CA", "250": "CA", "257": "CA", "263": "CA", "289": "CA",
    "306": "CA", "343": "CA", "354": "CA", "365": "CA", "367": "CA", "368": "CA", "382": "CA", "387": "CA",
    "403": "CA", "416": "CA", "418": "CA", "428": "CA", "431": "CA", "437": "CA", "438": "CA", "450": "CA",
    "460": "CA", "468": "CA", "474": "CA", "506": "CA", "514": "CA", "519": "CA", "548": "CA", "579": "CA",
    "581": "CA", "584": "CA", "587": "CA", "604": "CA", "613": "CA", "639": "CA", "647": "CA", "672": "CA",
    "683": "CA", "705": "CA", "709": "CA", "742": "CA", "753": "CA", "778": "CA", "780": "CA", "782": "CA",
    "807": "CA", "819": "CA", "825": "CA", "867": "CA", "873": "CA", "879": "CA", "902": "CA", "905": "CA",
    "942": "CA",
    "242": "BS", "246": "BB", "264": "AI", "268": "AG", "284": "VG", "340": "VI", "345": "KY", "441": "BM",
    "473": "GD", "649": "TC", "664": "MS", "671": "GU", "670": "MP", "684": "AS", "721": "SX", "758": "LC",
    "767": "DM", "784": "VC", "787": "PR", "939": "PR", "809": "DO", "829": "DO", "849": "DO", "868": "TT",
    "869": "KN", "876": "JM", "658": "JM",
}
NAMES = {
    "US": "United States", "CA": "Canada", "UK": "United Kingdom", "AU": "Australia", "RU": "Russia",
    "KZ": "Kazakhstan", "EG": "Egypt", "ZA": "South Africa", "GR": "Greece", "NL": "Netherlands", "BE": "Belgium",
    "FR": "France", "ES": "Spain", "HU": "Hungary", "IT": "Italy", "RO": "Romania", "CH": "Switzerland",
    "AT": "Austria", "DK": "Denmark", "SE": "Sweden", "NO": "Norway", "PL": "Poland", "DE": "Germany",
    "PE": "Peru", "MX": "Mexico", "CU": "Cuba", "AR": "Argentina", "BR": "Brazil", "CL": "Chile",
    "CO": "Colombia", "VE": "Venezuela", "MY": "Malaysia", "ID": "Indonesia", "PH": "Philippines",
    "NZ": "New Zealand", "SG": "Singapore", "TH": "Thailand", "JP": "Japan", "KR": "South Korea",
    "VN": "Vietnam", "CN": "China", "TR": "Turkey", "IN": "India", "PK": "Pakistan", "AF": "Afghanistan",
    "LK": "Sri Lanka", "MM": "Myanmar", "IR": "Iran", "SS": "South Sudan", "MA": "Morocco", "DZ": "Algeria",
    "TN": "Tunisia", "LY": "Libya", "GM": "Gambia", "SN": "Senegal", "MR": "Mauritania", "ML": "Mali",
    "GN": "Guinea", "CI": "Ivory Coast", "BF": "Burkina Faso", "NE": "Niger", "TG": "Togo", "BJ": "Benin",
    "MU": "Mauritius", "LR": "Liberia", "SL": "Sierra Leone", "GH": "Ghana", "NG": "Nigeria", "TD": "Chad",
    "CF": "Central African Republic", "CM": "Cameroon", "CV": "Cape Verde", "ST": "Sao Tome and Principe",
    "GQ": "Equatorial Guinea", "GA": "Gabon", "CG": "Congo", "CD": "DR Congo", "AO": "Angola",
    "GW": "Guinea-Bissau", "SC": "Seychelles", "SD": "Sudan", "RW": "Rwanda", "ET": "Ethiopia", "SO": "Somalia",
    "DJ": "Djibouti", "KE": "Kenya", "TZ": "Tanzania", "UG": "Uganda", "BI": "Burundi", "MZ": "Mozambique",
    "ZM": "Zambia", "MG": "Madagascar", "RE": "Reunion", "ZW": "Zimbabwe", "NA": "Namibia", "MW": "Malawi",
    "LS": "Lesotho", "BW": "Botswana", "SZ": "Eswatini", "KM": "Comoros", "SH": "Saint Helena", "ER": "Eritrea",
    "AW": "Aruba", "FO": "Faroe Islands", "GL": "Greenland", "GI": "Gibraltar", "PT": "Portugal",
    "LU": "Luxembourg", "IE": "Ireland", "IS": "Iceland", "AL": "Albania", "MT": "Malta", "CY": "Cyprus",
    "FI": "Finland", "BG": "Bulgaria", "LT": "Lithuania", "LV": "Latvia", "EE": "Estonia", "MD": "Moldova",
    "AM": "Armenia", "BY": "Belarus", "AD": "Andorra", "MC": "Monaco", "SM": "San Marino", "UA": "Ukraine",
    "RS": "Serbia", "ME": "Montenegro", "XK": "Kosovo", "HR": "Croatia", "SI": "Slovenia",
    "BA": "Bosnia and Herzegovina", "MK": "North Macedonia", "CZ": "Czechia", "SK": "Slovakia",
    "LI": "Liechtenstein", "FK": "Falkland Islands", "BZ": "Belize", "GT": "Guatemala", "SV": "El Salvador",
    "HN": "Honduras", "NI": "Nicaragua", "CR": "Costa Rica", "PA": "Panama", "HT": "Haiti", "GP": "Guadeloupe",
    "BO": "Bolivia", "GY": "Guyana", "EC": "Ecuador", "GF": "French Guiana", "PY": "Paraguay",
    "MQ": "Martinique", "SR": "Suriname", "UY": "Uruguay", "CW": "Curacao", "TL": "Timor-Leste", "BN": "Brunei",
    "NR": "Nauru", "PG": "Papua New Guinea", "TO": "Tonga", "SB": "Solomon Islands", "VU": "Vanuatu",
    "FJ": "Fiji", "PW": "Palau", "WS": "Samoa", "KI": "Kiribati", "NC": "New Caledonia", "TV": "Tuvalu",
    "PF": "French Polynesia", "FM": "Micronesia", "MH": "Marshall Islands", "KP": "North Korea",
    "HK": "Hong Kong", "MO": "Macao", "KH": "Cambodia", "LA": "Laos", "BD": "Bangladesh", "TW": "Taiwan",
    "MV": "Maldives", "LB": "Lebanon", "JO": "Jordan", "SY": "Syria", "IQ": "Iraq", "KW": "Kuwait",
    "SA": "Saudi Arabia", "YE": "Yemen", "OM": "Oman", "PS": "Palestine", "AE": "United Arab Emirates",
    "IL": "Israel", "BH": "Bahrain", "QA": "Qatar", "BT": "Bhutan", "MN": "Mongolia", "NP": "Nepal",
    "TJ": "Tajikistan", "TM": "Turkmenistan", "AZ": "Azerbaijan", "GE": "Georgia", "KG": "Kyrgyzstan",
    "UZ": "Uzbekistan", "BS": "Bahamas", "BB": "Barbados", "AI": "Anguilla", "AG": "Antigua and Barbuda",
    "VG": "British Virgin Islands", "VI": "US Virgin Islands", "KY": "Cayman Islands", "BM": "Bermuda",
    "GD": "Grenada", "TC": "Turks and Caicos", "MS": "Montserrat", "GU": "Guam", "MP": "Northern Mariana Islands",
    "AS": "American Samoa", "SX": "Sint Maarten", "LC": "Saint Lucia", "DM": "Dominica",
    "VC": "Saint Vincent and the Grenadines", "PR": "Puerto Rico", "DO": "Dominican Republic",
    "TT": "Trinidad and Tobago", "KN": "Saint Kitts and Nevis", "JM": "Jamaica",
}
UNKNOWN = "??"


def country_of(phone: str) -> str:
    """Country key of a +E.164 number ("" when it has no usable calling code)."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if not digits:
        return ""
    if digits[0] == "1":
        return _NANP.get(digits[1:4], "US") if len(digits) >= 4 else "US"
    if digits[0] == "7" and digits[1:2] in ("6", "7"):
        return "KZ"
    for size in (3, 2, 1):
        key = _DIAL.get(digits[:size])
        if key:
            return key
    return UNKNOWN


def country_name(key: str) -> str:
    """A readable name for a country key; keys the app does not know are shown as typed."""
    return NAMES.get(key) or key


def resolve(lead_country: str | None, phone: str) -> str:
    """The country a person counts for: the campaign list's country when they are a lead, else the number's."""
    return (lead_country or "").strip() or country_of(phone) or UNKNOWN
