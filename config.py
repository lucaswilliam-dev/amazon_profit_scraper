EMAIL = "fulfill@iminstock.com"
PASSWORD = "Amazon2024!!!!"
USE_EXISTING_BROWSER = False
REMOTE_DEBUGGING_PORT = 9222
CHROME_USER_DATA_DIR = r"C:\Users\Recompense\AppData\Local\Google\Chrome\User Data\Profile 9"

# MongoDB Configuration
MONGODB_ENABLED = True
MONGODB_CONNECTION_STRING = "mongodb://localhost:27017/"  # Change to your MongoDB connection string
MONGODB_DATABASE_NAME = "amazon"
MONGODB_COLLECTION_NAME = "unshipped_orders"

# Google Sheets Configuration
GOOGLE_SHEETS_ENABLED = True  # Set to True to enable Google Sheets
GOOGLE_SHEETS_CREDENTIALS_FILE = "key.json"  # Path to your Google Service Account JSON file
GOOGLE_SHEETS_SPREADSHEET_ID = "1ApV8FyyKvijVc7VmhdAw5hwzMSfsildWmYLahUCJEQw"  # Your Google Spreadsheet ID (from the URL)
GOOGLE_SHEETS_WORKSHEET_NAME = "Orders"  # Name of the worksheet/tab for saving orders
GOOGLE_SHEETS_PRODUCT_WORKSHEET_NAME = "Sheet1"  # Name of the worksheet/tab for product lookup (ASIN -> SOURCE)