# Пример настроек. Скопируй этот файл в config.py и впиши свои значения.
# config.py в git не попадает. Свои ключи никому не передавай и не коммить.

# Ключи Telegram Client API (my.telegram.org)
API_ID = 0
API_HASH = ''

# Токен своего бота от @BotFather
BOT_TOKEN = ''

# Telegram ID тех, кому доступен бот (узнать можно у @userinfobot)
MY_CHAT_IDS = [
    123456789,
]

# Какие подарки отслеживать
TARGET_GIFTS = [
    "B-day Candle", "Berry Box", "Big Year", "Bow Tie", "Bunny Muffin", 
    "Candle Lamp", "Candy Cane", "Chill Flame",
    
    "Clover Pin", "Cookie Heart", "Crystal Ball", "Cupid Charm", "Desk Calendar",
    
    "Easter Egg", "Electric Skull", "Eternal Candle", "Eternal Rose", 
    "Evil Eye", "Faith Amulet", "Fine Pen", "Fresh Socks",
    
    "Hanging Star", "Happy Brownie", "Hex Pot", "Holiday Drink", 
    "Homemade Cake", "Hypno Lollipop", "I love you", "Ice Cream", 
    "Ice Cream Scoops", "Input Key", "Instant Ramen", "Ionic Dryer",
    
    "Jack in the Box", "Jelly Bunny", "Jester Hat", "Jingle Bells", 
    "Jolly Chimp", "Joyful Bundle", "Khabib's Papakha", "Kissed Frog", 
    "Kitty Medallion", "Liberty Figure", "Light Sword", "Lol Pop", 
    "Loot Bag", "Love Candle", "Love Potion",
    
    "Low Rider", "Lunar Snake", "Lush Bouquet", "Mad Pumpkin", 
    "Money Pot", "Mood Pack", "Moon Pendant", "Mousse Cake", "Neko Helmet",
    
    "Pool Float", "Pretty Posy", "Rare Bird", "Record Player", 
    "Restless Jar", "Roses", "Sakura Flower", "Santa Hat", "Sharp Tongue",
    
    "Skull Flower", "Sky Stilettos", "Sleigh Bell", "Snake Box", 
    "Snoop Cigar", "Snoop Dogg", "Snow Globe", "Snow Mittens", 
    "Spiced Wine", "Spring Basket", "Spy Agaric", "Star Notepad", 
    "Stellar Rocket", "Surge Board", "Swag Bag", "Mirage Lamp",

    "UFC Strike", "Lucky Locket", "Trapped Heart", "Flying Broom",
    "Voodoo Doll", "Rare Bird", "Vintage Cigar", "Signet Ring",
    "Neko Helmet", "Low Rider", "Swiss Watch", "Bling Blinky",
    "Electric Skull", "Bonded Ring", "Sharp Tongue", "Kissed Frog",
    "Magic Potion", "Resistance Dog", "Ion Gem"
]

# Аккаунты для проверки профилей. Вход: python login_accounts.py
# Файлы *.session дают полный доступ к аккаунту, их тоже никому не передавай.
ACCOUNTS = [
    {"name": "acc1", "session": "acc1_session"},
]

# Запасной ключ ленты 0351. Обычно можно оставить пустым: парсер берёт его с сайта сам.
O351_KEY = ""
