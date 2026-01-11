import logging
import re
import time
import json
from datetime import datetime, timedelta
from playwright.sync_api import BrowserContext, Page, sync_playwright
import config as config

# Constants
SORT_PARAMETER = "ship_by_desc"  # Sort orders by ship-by date descending

# Order type URLs
ORDER_TYPE_URLS = {
	"unshipped": "https://sellercentral.amazon.com/orders-v3/mfn/unshipped",
	"pending": "https://sellercentral.amazon.com/orders-v3/mfn/pending",
	"canceled": "https://sellercentral.amazon.com/orders-v3/mfn/canceled",
	"shipped": "https://sellercentral.amazon.com/orders-v3/mfn/shipped"
}

# Collection names for each order type
ORDER_TYPE_COLLECTIONS = {
	"unshipped": "unshipped_orders",
	"pending": "pending_orders",
	"canceled": "canceled_orders",
	"shipped": "shipped_orders"
}

# MongoDB import (optional - only if enabled)
try:
	from pymongo import MongoClient
	from pymongo.errors import ConnectionFailure, DuplicateKeyError
	MONGODB_AVAILABLE = True
except ImportError:	
	MONGODB_AVAILABLE = False
	logging.warning("pymongo not installed. MongoDB functionality will be disabled.")

# Google Sheets import (optional - only if enabled)
try:
	import gspread
	import gspread.exceptions
	from google.oauth2.service_account import Credentials
	GOOGLE_SHEETS_AVAILABLE = True
except ImportError:
	GOOGLE_SHEETS_AVAILABLE = False
	logging.warning("gspread not installed. Google Sheets functionality will be disabled.")

def is_logged_in(context: BrowserContext) -> bool:
	"""
	Check if already logged in to Amazon Seller Central.
	"""	
	page = context.new_page()
	try:
		page.goto("https://sellercentral.amazon.com", timeout=30000)
		page.wait_for_timeout(2000)
		
		# Check if we're on the login page or dashboard
		# If login link exists, we're not logged in
		login_link = page.locator("//a[.//text()='Log in']")
		if login_link.count() > 0:
			return False
		
		# Check for elements that indicate we're logged in (dashboard, orders page, etc.)
		# Look for common seller central elements
		orders_link = page.locator("//a[contains(@href, 'orders')] | //a[contains(text(), 'Orders')]")
		if orders_link.count() > 0:
			logging.info("Already logged in - session is active.")
			return True
		
		# If URL doesn't contain login, we're probably logged in
		if "signin" not in page.url.lower() and "login" not in page.url.lower():
			logging.info("Already logged in - session is active.")
			return True
		
		return False
	except Exception as e:
		logging.warning(f"Could not verify login status: {e}")
		return False
	finally:
		page.close()

def login(context: BrowserContext, email: str, password: str):
	"""
	Login to Amazon Seller Central.
	"""
	page = context.new_page()
	try:
		logging.info("Logging in...")
		page.goto("https://sellercentral.amazon.com", timeout=30000)
		page.wait_for_load_state("domcontentloaded", timeout=15000)
		
		# Click login link
		logging.info("Clicking login link...")
		page.click("//a[.//text()='Log in']", timeout=10000)
		page.wait_for_load_state("domcontentloaded", timeout=15000)
		
		# Wait for email field and fill it
		logging.info("Waiting for email field...")
		page.wait_for_selector("//input[@type='email']", timeout=15000)
		logging.info("Filling email...")
		page.fill("//input[@type='email']", email, timeout=10000)
		
		# Click Continue button after entering email
		logging.info("Looking for Continue button...")
		page.wait_for_timeout(1000)  # Small wait for button to be ready
		
		# Try multiple selectors for the Continue button
		continue_button_selectors = [
			"//button[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'continue')]",
			"//input[@type='submit' and contains(translate(@value, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'continue')]",
			"//button[@type='submit']",
			"//input[@type='submit']",
			"//button[contains(@class, 'continue')]",
			"//button[contains(@id, 'continue')]",
		]
		
		button_clicked = False
		for selector in continue_button_selectors:
			try:
				button = page.locator(selector).first
				if button.count() > 0:
					button.wait_for(timeout=5000, state="visible")
					if button.is_visible():
						logging.info(f"Found Continue button, clicking...")
						button.click(timeout=5000)
						page.wait_for_load_state("domcontentloaded", timeout=10000)
						page.wait_for_timeout(2000)  # Wait for password field to appear
						button_clicked = True
						break
			except Exception as e:
				logging.debug(f"Selector {selector[:50]}... failed: {e}")
				continue
		
		if not button_clicked:
			logging.warning("Could not find Continue button. Trying to proceed anyway...")
		
		# Wait for password field to appear and fill it
		logging.info("Waiting for password field...")
		page.wait_for_selector("//input[@type='password']", timeout=15000)
		logging.info("Filling password...")
		page.fill("//input[@type='password']", password, timeout=10000)
		
		# Check remember me checkbox (if present)
		logging.info("Checking remember me checkbox...")
		try:
			page.check("//input[@type='checkbox']", timeout=5000)
		except:
			logging.debug("Checkbox not found or already checked, continuing...")
		
		# Submit login form
		logging.info("Submitting login form...")
		page.click("//input[@type='submit']", timeout=10000)
		
		# Wait for OTP page or redirect
		logging.info("Waiting for OTP verification page...")
		page.wait_for_timeout(3000)  # Wait for page to load
		
		input("Awaiting OTP verification. After entering OTP, press Enter to continue...")
		
		# Verify login was successful
		logging.info("Verifying login status...")
		page.wait_for_timeout(5000)  # Wait for redirect after OTP
		
		# Check if we're still on login/signin page
		current_url = page.url.lower()
		if "signin" in current_url or "login" in current_url or "ap/signin" in current_url:
			logging.error("Login verification failed - still on login page")
			raise Exception("Login failed: Still on login/signin page after OTP input")
		
		# Check for dashboard elements to confirm login
		try:
			page.wait_for_selector("//a[contains(@href, 'orders')] | //a[contains(text(), 'Orders')]", timeout=10000)
			logging.info("Login successful - dashboard elements found")
		except:
			# If no orders link found, check URL
			if "sellercentral" in current_url and "signin" not in current_url:
				logging.info("Login successful - redirected to seller central")
			else:
				logging.warning("Could not verify login success, but proceeding...")
		
		logging.info("Login process completed successfully.")

	finally:
		page.close()

def navigate_to_orders_page(page: Page, order_type: str = "unshipped"):
	"""
	Navigate to the orders page for the specified order type (already sorted by ship-by date descending).
	Supported order types: "unshipped", "pending", "canceled", "shipped"
	"""
	if order_type not in ORDER_TYPE_URLS:
		logging.error(f"Invalid order type: {order_type}. Must be one of: {list(ORDER_TYPE_URLS.keys())}")
		return False
	
	try:
		order_type_display = order_type.capitalize()
		logging.info(f"Navigating to {order_type_display} orders page (sorted by ship-by date)...")
		base_url = ORDER_TYPE_URLS[order_type]
		url = f"{base_url}?sort={SORT_PARAMETER}&page=1"
		page.goto(url, timeout=60000)
		page.wait_for_load_state("networkidle", timeout=30000)
		page.wait_for_timeout(3000)  # Wait for page to fully load
		logging.info(f"Successfully navigated to {order_type_display} orders page.")
		return True
	except Exception as e:
		logging.error(f"Error navigating to {order_type} orders page: {e}")
		return False

def navigate_to_unshipped_orders(page: Page):
	"""
	Navigate to the unshipped orders page (already sorted by ship-by date descending).
	Legacy function for backward compatibility - calls navigate_to_orders_page.
	"""
	return navigate_to_orders_page(page, "unshipped")

def extract_customer_info(context: BrowserContext, order_number: str) -> dict:
	"""
	Extract customer information from the order detail page.
	Returns dict with customer_name, address, city, state, zip_code.
	"""
	customer_info = {
		'customer_name': '',
		'address': '',
		'city': '',
		'state': '',
		'zip_code': ''
	}
	
	if not order_number:
		return customer_info
	
	order_page = context.new_page()
	try:
		# Construct order detail page URL
		# Format: https://sellercentral.amazon.com/orders-v3/order/{order_number}
		order_url = f"https://sellercentral.amazon.com/orders-v3/order/{order_number}"
		logging.debug(f"Extracting customer info from order page: {order_url}")
		order_page.goto(order_url, timeout=60000)
		order_page.wait_for_load_state("domcontentloaded", timeout=30000)
		order_page.wait_for_timeout(3000)  # Wait for page to load
		
		page_text = order_page.inner_text("body")
		
		# 1. Extract Customer Name
		try:
			name_selectors = [
				"//*[contains(@class, 'buyer-name')]",
				"//*[contains(@class, 'customer-name')]",
				"//*[contains(text(), 'Buyer:')]/following-sibling::*[1]",
				"//*[contains(text(), 'Customer:')]/following-sibling::*[1]",
				"//*[contains(text(), 'Ship to:')]/following-sibling::*[1]",
			]
			
			for selector in name_selectors:
				try:
					name_elem = order_page.locator(selector).first
					if name_elem.count() > 0:
						name_text = name_elem.inner_text().strip()
						if name_text and len(name_text) > 1:
							customer_info['customer_name'] = name_text
							break
				except:
					continue
			
			# Fallback: search for name patterns in page text
			if not customer_info['customer_name']:
				# Look for patterns like "Ship to: John Doe" or "Buyer: Jane Smith"
				name_patterns = [
					r'(?:Ship to|Buyer|Customer)[:\s]+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)',
					r'Ship to:\s*([^\n]+)',
					r'Buyer:\s*([^\n]+)',
				]
				for pattern in name_patterns:
					name_match = re.search(pattern, page_text, re.IGNORECASE)
					if name_match:
						customer_info['customer_name'] = name_match.group(1).strip()
						break
		except Exception as e:
			logging.debug(f"Error extracting customer name: {e}")
		
		# 2. Extract Address (street address)
		try:
			address_selectors = [
				"//*[contains(@class, 'shipping-address')]",
				"//*[contains(@class, 'address-line1')]",
				"//*[contains(@class, 'street-address')]",
				"//*[contains(text(), 'Address:')]/following-sibling::*[1]",
			]
			
			for selector in address_selectors:
				try:
					addr_elem = order_page.locator(selector).first
					if addr_elem.count() > 0:
						addr_text = addr_elem.inner_text().strip()
						if addr_text and len(addr_text) > 5:
							customer_info['address'] = addr_text
							break
				except:
					continue
			
			# Fallback: search for address patterns
			if not customer_info['address']:
				# Look for address patterns (numbers followed by street name)
				address_pattern = r'(\d+\s+[A-Za-z0-9\s]+(?:Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Boulevard|Blvd|Court|Ct|Way|Place|Pl))'
				addr_match = re.search(address_pattern, page_text, re.IGNORECASE)
				if addr_match:
					customer_info['address'] = addr_match.group(1).strip()
		except Exception as e:
			logging.debug(f"Error extracting address: {e}")
		
		# 3. Extract City, State, Zip Code (usually together)
		try:
			# Look for city, state zip pattern (e.g., "Los Angeles, CA 90001" or "New York, NY 10001")
			city_state_zip_pattern = r'([A-Za-z\s]+),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)'
			csz_match = re.search(city_state_zip_pattern, page_text)
			if csz_match:
				customer_info['city'] = csz_match.group(1).strip()
				customer_info['state'] = csz_match.group(2).strip()
				customer_info['zip_code'] = csz_match.group(3).strip()
			else:
				# Try separate extraction
				# City
				city_selectors = [
					"//*[contains(@class, 'city')]",
					"//*[contains(@class, 'shipping-city')]",
				]
				for selector in city_selectors:
					try:
						city_elem = order_page.locator(selector).first
						if city_elem.count() > 0:
							customer_info['city'] = city_elem.inner_text().strip()
							break
					except:
						continue
				
				# State
				state_selectors = [
					"//*[contains(@class, 'state')]",
					"//*[contains(@class, 'shipping-state')]",
				]
				for selector in state_selectors:
					try:
						state_elem = order_page.locator(selector).first
						if state_elem.count() > 0:
							customer_info['state'] = state_elem.inner_text().strip()
							break
					except:
						continue
				
				# Zip Code
				zip_pattern = r'\b(\d{5}(?:-\d{4})?)\b'
				zip_match = re.search(zip_pattern, page_text)
				if zip_match:
					customer_info['zip_code'] = zip_match.group(1).strip()
		except Exception as e:
			logging.debug(f"Error extracting city/state/zip: {e}")
		
		logging.debug(f"Extracted customer info for order {order_number}: {customer_info}")
		return customer_info
		
	except Exception as e:
		logging.debug(f"Error extracting customer info from order page: {e}")
		return customer_info
	finally:
		order_page.close()

def extract_orders_from_page(page: Page) -> list:
	"""
	Extract order information from the current page.
	Target fields: Order Number, Order Date, Title, ASIN, Product link, Quantity, Item subtotal
	Note: Customer info (name, address, city, state, zip_code) is extracted separately from order detail pages.
	Returns a list of order dictionaries.
	"""
	orders = []
	try:
		logging.info("Extracting orders from current page...")
		page.wait_for_timeout(2000)  # Wait for table to load
		
		# Wait for orders table to appear
		try:
			page.wait_for_selector("//table | //*[contains(@class, 'order')] | //*[contains(@data-testid, 'order')]", timeout=15000)
		except:
			logging.warning("Orders table not found with standard selectors.")
		
		# Find all order rows in the table
		# Try multiple strategies to find order rows
		order_row_selectors = [
			"//table//tbody//tr",
			"//table//tr[contains(@class, 'order')]",
			"//*[contains(@data-testid, 'order-row')]",
			"//tr[.//a[contains(@href, 'order')]]",
		]
		
		order_rows = None
		for selector in order_row_selectors:
			try:
				rows = page.locator(selector)
				row_count = rows.count()
				if row_count > 0:
					order_rows = rows
					logging.info(f"Found {row_count} order rows using selector: {selector[:50]}...")
					break
			except Exception as e:
				logging.debug(f"Selector {selector[:50]}... failed: {e}")
				continue
		
		if order_rows is None or order_rows.count() == 0:
			logging.warning("No order rows found on page.")
			return orders
		
		row_count = order_rows.count()
		# Extract data from each row
		for i in range(row_count):
			try:
				row = order_rows.nth(i)
				order_data = {}
				
				# 1. Extract Order Number (format: 123-1234567-1234567)
				order_id_match = None
				try:
					row_text = row.inner_text()
					order_id_match = re.search(r'\d{3}-\d{7}-\d{7}', row_text)
					if order_id_match:
						order_data['order_number'] = order_id_match.group()
				except:
					pass
				
				# Try to find order ID in links
				if not order_id_match:
					try:
						order_link = row.locator("//a[contains(@href, 'order')]").first
						if order_link.count() > 0:
							link_text = order_link.inner_text()
							href = order_link.get_attribute("href") or ""
							order_id_match = re.search(r'\d{3}-\d{7}-\d{7}', link_text + " " + href)
							if order_id_match:
								order_data['order_number'] = order_id_match.group()
					except:
						pass
				
				if not order_data.get('order_number'):
					logging.debug(f"Could not extract order number from row {i}, skipping...")
					continue
				
				# 2. Extract Order Date
				try:
					order_date = None
					row_text = row.inner_text()
					
					# Look for date patterns like "8/7/2023 1:40 PM PDT" or "1/3/2026 7:11 AM PST"
					# Pattern: MM/DD/YYYY HH:MM AM/PM TZ
					date_patterns = [
						r'(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}\s+(?:AM|PM)\s+(?:PST|PDT|EST|EDT|CST|CDT|MST|MDT|UTC))',
						r'(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}\s+(?:AM|PM))',
						r'(\d{1,2}/\d{1,2}/\d{4})',
					]
					
					for pattern in date_patterns:
						date_match = re.search(pattern, row_text)
						if date_match:
							order_date = date_match.group(1).strip()
							break
					
					# Also try to find date in specific elements
					if not order_date:
						date_selectors = [
							"//*[contains(@class, 'order-date')]",
							"//*[contains(@class, 'date')]",
							"//*[contains(text(), '/202')]",  # Contains year
							"//*[contains(text(), '/2023')]",
							"//*[contains(text(), '/2024')]",
							"//*[contains(text(), '/2025')]",
							"//*[contains(text(), '/2026')]",
						]
						
						for selector in date_selectors:
							try:
								date_elem = row.locator(selector).first
								if date_elem.count() > 0:
									date_text = date_elem.inner_text().strip()
									# Extract date pattern from the text
									for pattern in date_patterns:
										date_match = re.search(pattern, date_text)
										if date_match:
											order_date = date_match.group(1).strip()
											break
									if order_date:
										break
							except:
								continue
					
					order_data['order_date'] = order_date if order_date else ""
				except Exception as e:
					logging.debug(f"Error extracting order date from row {i}: {e}")
					order_data['order_date'] = ""
				
				# 3. Extract Product Title
				try:
					# Look for product title in various locations
					title_selectors = [
						"//a[contains(@href, '/dp/')]",
						"//a[contains(@href, '/product/')]",
						"//*[contains(@class, 'product-title')]",
						"//*[contains(@class, 'title')]",
						"//span[contains(@class, 'product-title')]",
						"//div[contains(@class, 'product-title')]",
					]
					
					title = None
					for selector in title_selectors:
						try:
							title_elem = row.locator(selector).first
							if title_elem.count() > 0:
								title_text = title_elem.inner_text().strip()
								if title_text and len(title_text) > 5:  # Valid title should be longer
									title = title_text
									break
						except:
							continue
					
					# Fallback: look for text that might be a product title
					if not title:
						try:
							# Look for links that might contain product titles
							links = row.locator("//a")
							for j in range(min(5, links.count())):
								link = links.nth(j)
								link_text = link.inner_text().strip()
								href = link.get_attribute("href") or ""
								# If link contains /dp/ or /product/, it's likely a product link
								if ("/dp/" in href or "/product/" in href) and len(link_text) > 5:
									title = link_text
									break
						except:
							pass
					
					order_data['title'] = title if title else ""
				except Exception as e:
					logging.debug(f"Error extracting title from row {i}: {e}")
					order_data['title'] = ""
				
				# 3. Extract ASIN (Amazon Standard Identification Number)
				# ASIN format: 10 characters, alphanumeric (e.g., B08XYZ1234)
				# IMPORTANT: Use relative XPath (starting with .//) to search only within this row
				try:
					asin = None
					
					# Method 1: Look for ASIN label text (e.g., "ASIN: B08XYZ1234") - most reliable on seller central
					# This is the primary method since ASIN is explicitly labeled on the page
					try:
						# Search for text containing "ASIN:" followed by the ASIN value
						# Use relative XPath (.//) to search only within this row
						row_text = row.inner_text()
						# Look for "ASIN:" or "ASIN " followed by 10-character alphanumeric code
						asin_match = re.search(r'ASIN[:\s]+([A-Z0-9]{10})', row_text, re.IGNORECASE)
						if asin_match:
							potential_asin = asin_match.group(1).upper()
							# Validate: ASIN should start with a letter and be exactly 10 chars
							if len(potential_asin) == 10 and potential_asin[0].isalpha():
								asin = potential_asin
								logging.debug(f"Found ASIN via label in row {i}: {asin}")
					except Exception as e:
						logging.debug(f"Method 1 (ASIN label) failed for row {i}: {e}")
					
					# Method 2: Extract ASIN from product link URLs within this row only
					# Use relative XPath (.//) to ensure we only search within this specific row
					if not asin:
						try:
							product_links = row.locator(".//a[contains(@href, '/dp/')] | .//a[contains(@href, '/product/')]")
							for j in range(min(5, product_links.count())):
								try:
									link = product_links.nth(j)
									href = link.get_attribute("href") or ""
									# ASIN is often in URL like /dp/B08XYZ1234 or /product/B08XYZ1234
									asin_match = re.search(r'/dp/([A-Z0-9]{10})|/product/([A-Z0-9]{10})', href, re.IGNORECASE)
									if asin_match:
										potential_asin = (asin_match.group(1) or asin_match.group(2)).upper()
										# Validate: ASIN should start with a letter
										if potential_asin and len(potential_asin) == 10 and potential_asin[0].isalpha():
											asin = potential_asin
											logging.debug(f"Found ASIN via product URL in row {i}: {asin}")
											break
								except:
									continue
						except Exception as e:
							logging.debug(f"Method 2 (product URL) failed for row {i}: {e}")
					
					# Method 3: Look for ASIN in elements with ASIN-related classes/attributes within this row
					if not asin:
						try:
							# Use relative XPath to search only within this row
							asin_label_selectors = [
								".//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'asin')]",
								".//*[contains(@class, 'asin')]",
								".//*[contains(@data-testid, 'asin')]",
								".//*[contains(@id, 'asin')]",
							]
							for selector in asin_label_selectors:
								try:
									asin_elem = row.locator(selector).first
									if asin_elem.count() > 0:
										asin_text = asin_elem.inner_text()
										# Look for ASIN pattern near "ASIN" label
										asin_match = re.search(r'ASIN[:\s]*([A-Z0-9]{10})', asin_text, re.IGNORECASE)
										if asin_match:
											potential_asin = asin_match.group(1).upper()
											if len(potential_asin) == 10 and potential_asin[0].isalpha():
												asin = potential_asin
												logging.debug(f"Found ASIN via ASIN element in row {i}: {asin}")
												break
								except:
									continue
						except Exception as e:
							logging.debug(f"Method 3 (ASIN elements) failed for row {i}: {e}")
					
					# Method 4: Look in table cells/columns within this row only
					if not asin:
						try:
							# Use relative XPath to search only within this row
							cells = row.locator(".//td | .//div[contains(@class, 'cell')] | .//span | .//div")
							for j in range(min(15, cells.count())):
								try:
									cell = cells.nth(j)
									cell_text = cell.inner_text()
									# Look for ASIN pattern in cell text
									# Prefer pattern that looks like "ASIN: B08XYZ1234"
									asin_match = re.search(r'ASIN[:\s]+([A-Z0-9]{10})', cell_text, re.IGNORECASE)
									if asin_match:
										potential_asin = asin_match.group(1).upper()
										if len(potential_asin) == 10 and potential_asin[0].isalpha():
											asin = potential_asin
											logging.debug(f"Found ASIN in cell {j} of row {i}: {asin}")
											break
									# Fallback: look for standalone 10-char alphanumeric starting with letter
									if not asin:
										asin_match = re.search(r'\b([A-Z0-9]{10})\b', cell_text)
										if asin_match:
											potential_asin = asin_match.group(1).upper()
											# Validate: ASIN should start with letter, be 10 chars, exclude order numbers
											if len(potential_asin) == 10 and potential_asin[0].isalpha():
												# Exclude order numbers (contain dashes) and pure digits
												if '-' not in potential_asin and not potential_asin.isdigit():
													# Make sure it's not part of a URL (would have /dp/ or /product/)
													if '/dp/' not in cell_text and '/product/' not in cell_text:
														asin = potential_asin
														logging.debug(f"Found ASIN in cell {j} of row {i} (fallback): {asin}")
														break
								except:
									continue
						except Exception as e:
							logging.debug(f"Method 4 (table cells) failed for row {i}: {e}")
					
					order_data['asin'] = asin if asin else ""
					if asin:
						logging.info(f"Row {i}: Extracted ASIN = {asin}")
					else:
						logging.warning(f"Row {i}: Could not extract ASIN")
				except Exception as e:
					logging.error(f"Error extracting ASIN from row {i}: {e}")
					order_data['asin'] = ""
				
				# 4. Extract Product Link
				try:
					product_url = None
					# Look for product links (links to product pages)
					product_link_selectors = [
						"//a[contains(@href, '/dp/')]",
						"//a[contains(@href, '/product/')]",
						"//a[contains(@href, '/gp/product/')]",
						"//a[contains(@href, 'amazon.com') and contains(@href, '/dp/')]",
						"//a[contains(@href, 'amazon.com') and contains(@href, '/product/')]",
					]
					
					for selector in product_link_selectors:
						try:
							link_elem = row.locator(selector).first
							if link_elem.count() > 0:
								href = link_elem.get_attribute("href") or ""
								if href:
									# Get full URL if it's relative
									if href.startswith("//"):
										product_url = "https:" + href
									elif href.startswith("/"):
										product_url = "https://www.amazon.com" + href
									elif href.startswith("http"):
										product_url = href
									else:
										product_url = "https://www.amazon.com/" + href
									
									# Clean up URL (remove query parameters that might be tracking)
									if product_url:
										# Keep only the base product URL
										if "/dp/" in product_url:
											# Extract ASIN from URL and create clean product URL
											asin_match = re.search(r'/dp/([A-Z0-9]{10})', product_url)
											if asin_match:
												product_url = f"https://www.amazon.com/dp/{asin_match.group(1)}"
										elif "/product/" in product_url:
											asin_match = re.search(r'/product/([A-Z0-9]{10})', product_url)
											if asin_match:
												product_url = f"https://www.amazon.com/dp/{asin_match.group(1)}"
									
									break
						except:
							continue
					
					# Fallback: construct product URL from ASIN if we have it
					if not product_url and order_data.get('asin'):
						product_url = f"https://www.amazon.com/dp/{order_data['asin']}"
					
					order_data['product_link'] = product_url if product_url else ""
				except Exception as e:
					logging.debug(f"Error extracting product link from row {i}: {e}")
					order_data['product_link'] = ""
				
				# 5. Extract Quantity
				try:
					quantity = None
					row_text = row.inner_text()
					
					# Look for quantity patterns - usually a number near "Quantity" label
					quantity_selectors = [
						"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'quantity')]",
						"//*[contains(@class, 'quantity')]",
						"//*[contains(@data-testid, 'quantity')]",
					]
					
					for selector in quantity_selectors:
						try:
							quantity_elem = row.locator(selector).first
							if quantity_elem.count() > 0:
								quantity_text = quantity_elem.inner_text().strip()
								# Extract number from text (e.g., "Quantity: 2" or just "2")
								quantity_match = re.search(r'(\d+)', quantity_text)
								if quantity_match:
									quantity = quantity_match.group(1)
									break
						except:
							continue
					
					# Fallback: look for standalone numbers that might be quantity
					# Usually appears near product info, before price
					if not quantity:
						try:
							# Look for simple number patterns in the row
							# Quantity is usually a small integer (1-999)
							quantity_patterns = [
								r'\bQuantity[:\s]*(\d+)\b',
								r'\bQty[:\s]*(\d+)\b',
								r'\b(\d+)\s*(?:x|×|pcs|pieces|items?)\b',
							]
							for pattern in quantity_patterns:
								quantity_match = re.search(pattern, row_text, re.IGNORECASE)
								if quantity_match:
									quantity = quantity_match.group(1)
									break
						except:
							pass
					
					order_data['quantity'] = quantity if quantity else ""
				except Exception as e:
					logging.debug(f"Error extracting quantity from row {i}: {e}")
					order_data['quantity'] = ""
				
				# 6. Extract Item Subtotal
				try:
					item_subtotal = None
					
					# First, try to find "Item subtotal" text and get the price value near it
					# Look for various patterns: "Item subtotal", "Item Subtotal", etc.
					subtotal_label_selectors = [
						"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'item subtotal')]",
						"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'item-subtotal')]",
						"//*[contains(text(), 'Item subtotal')]",
						"//*[contains(text(), 'Item Subtotal')]",
						"//*[contains(text(), 'Item Subtotal')]",
					]
					
					for label_selector in subtotal_label_selectors:
						try:
							label_elem = row.locator(label_selector).first
							if label_elem.count() > 0:
								# Try to find price in the same element or nearby
								label_text = label_elem.inner_text().strip()
								# Look for price in the label text itself (handle US$214.00 format)
								price_match = re.search(r'(?:US\$|\$|USD\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', label_text)
								if price_match:
									item_subtotal = price_match.group(1)
									# Normalize: handle formats like 214.00, 1,214.00, 214,00
									if ',' in item_subtotal and '.' in item_subtotal:
										# Format: 1,214.00 (US format with thousands separator)
										item_subtotal = item_subtotal.replace(',', '')
									elif ',' in item_subtotal and item_subtotal.count(',') == 1:
										# Format: 214,00 (European decimal separator)
										item_subtotal = item_subtotal.replace(',', '.')
									# Format: 214.00 (already correct, no change needed)
									break
								
								# Try to find price in parent or sibling elements
								try:
									parent = label_elem.locator("..")
									if parent.count() > 0:
										parent_text = parent.first.inner_text()
										price_match = re.search(r'(?:US\$|\$|USD\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', parent_text)
										if price_match:
											item_subtotal = price_match.group(1)
											# Normalize: handle formats like 214.00, 1,214.00, 214,00
											if ',' in item_subtotal and '.' in item_subtotal:
												item_subtotal = item_subtotal.replace(',', '')
											elif ',' in item_subtotal and item_subtotal.count(',') == 1:
												item_subtotal = item_subtotal.replace(',', '.')
											break
								except:
									pass
								
								# Try following sibling
								try:
									next_sibling = label_elem.locator("../following-sibling::*[1]")
									if next_sibling.count() > 0:
										sibling_text = next_sibling.first.inner_text()
										price_match = re.search(r'(?:US\$|\$|USD\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', sibling_text)
										if price_match:
											item_subtotal = price_match.group(1)
											# Normalize: handle formats like 214.00, 1,214.00, 214,00
											if ',' in item_subtotal and '.' in item_subtotal:
												item_subtotal = item_subtotal.replace(',', '')
											elif ',' in item_subtotal and item_subtotal.count(',') == 1:
												item_subtotal = item_subtotal.replace(',', '.')
											break
								except:
									pass
						except:
							continue
					
					# Fallback: search entire row text for subtotal patterns
					if not item_subtotal:
						try:
							row_text = row.inner_text()
							# Look for patterns like "Item subtotal: US$214.00" or "Item Subtotal US$214.00"
							# Handle US$, $, or USD prefixes
							subtotal_patterns = [
								r'(?:item\s+subtotal|item-subtotal)[:\s]*(?:US\$|\$|USD\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})',
								r'(?:item\s+subtotal|item-subtotal).*?(?:US\$|\$|USD\s*)?(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})',
							]
							for pattern in subtotal_patterns:
								subtotal_match = re.search(pattern, row_text, re.IGNORECASE)
								if subtotal_match:
									item_subtotal = subtotal_match.group(1)
									# Normalize: handle formats like 214.00, 1,214.00, 214,00
									if ',' in item_subtotal and '.' in item_subtotal:
										item_subtotal = item_subtotal.replace(',', '')
									elif ',' in item_subtotal and item_subtotal.count(',') == 1:
										item_subtotal = item_subtotal.replace(',', '.')
									break
						except:
							pass
					
					# Final fallback: look for price patterns that might be item subtotal
					# (usually appears after quantity and before shipping info)
					if not item_subtotal:
						try:
							row_text = row.inner_text()
							# Look for US$ or $ followed by digits (common format in Amazon)
							price_matches = re.findall(r'(?:US\$|\$|USD\s*)(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', row_text)
							if price_matches:
								# Take the last price match (often item subtotal is last price before shipping)
								# Or look for price near "subtotal" keyword
								if "subtotal" in row_text.lower():
									for price in reversed(price_matches):
										# Check if this price is near "subtotal" text
										price_pos = row_text.rfind(price)
										subtotal_pos = row_text.lower().rfind("subtotal")
										if abs(price_pos - subtotal_pos) < 100:  # Within 100 chars
											item_subtotal = price
											# Normalize: handle formats like 214.00, 1,214.00, 214,00
											if ',' in item_subtotal and '.' in item_subtotal:
												item_subtotal = item_subtotal.replace(',', '')
											elif ',' in item_subtotal and item_subtotal.count(',') == 1:
												item_subtotal = item_subtotal.replace(',', '.')
											break
						except:
							pass
					
					order_data['item_subtotal'] = item_subtotal if item_subtotal else ""
				except Exception as e:
					logging.debug(f"Error extracting item subtotal from row {i}: {e}")
					order_data['item_subtotal'] = ""
				
				orders.append(order_data)
				logging.debug(f"Extracted order: {order_data.get('order_number')} - {order_data.get('title', 'No title')[:50]}")
				
			except Exception as e:
				logging.debug(f"Error processing row {i}: {e}")
				continue
		
		logging.info(f"Extracted {len(orders)} orders from current page.")
		return orders
		
	except Exception as e:
		logging.error(f"Error extracting orders from page: {e}")
		return orders

def get_pagination_info(page: Page) -> dict:
	"""
	Get pagination information from the orders page.
	Returns dict with current_page, total_pages, has_next, etc.
	"""
	pagination = {
		"current_page": 1,
		"total_pages": 1,
		"has_next": False,
		"has_prev": False
	}
	
	try:
		# Look for pagination text like "Showing orders 1 - 100 of 500"
		# Exclude script tags and look for actual pagination text
		pagination_selectors = [
			"//*[contains(text(), 'Showing') and not(self::script)]",
			"//*[contains(text(), 'Page') and not(self::script)]",
			"//*[contains(text(), 'of') and contains(text(), 'orders')]",
		]
		
		pagination_text_found = False
		for selector in pagination_selectors:
			try:
				pagination_elem = page.locator(selector).first
				if pagination_elem.count() > 0:
					text = pagination_elem.inner_text().strip()
					# Filter out JavaScript code
					if "var " in text or "function" in text or "getTime" in text:
						continue
					
					logging.info(f"Pagination text: {text}")
					pagination_text_found = True
					
					# Extract numbers
					matches = re.findall(r'\d+', text)
					if len(matches) >= 3:
						start = int(matches[0])
						end = int(matches[1])
						total = int(matches[2])
						
						# Calculate pages
						items_per_page = end - start + 1
						total_pages = (total + items_per_page - 1) // items_per_page if items_per_page > 0 else 1
						current_page = (start - 1) // items_per_page + 1 if items_per_page > 0 else 1
						
						pagination["current_page"] = current_page
						pagination["total_pages"] = total_pages
						pagination["has_next"] = current_page < total_pages
						pagination["has_prev"] = current_page > 1
						break
			except:
				continue
		
		# Also check for next/prev buttons (more reliable)
		try:
			next_button = page.locator("//a[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'next')] | //button[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'next')]")
			if next_button.count() > 0:
				# Check if button is visible and enabled
				first_button = next_button.first
				if first_button.is_visible():
					# Check if it's not disabled
					disabled = first_button.get_attribute("disabled") or first_button.get_attribute("aria-disabled")
					if not disabled:
						pagination["has_next"] = True
		except:
			pass
		
		# Fallback: check URL for page parameter
		current_url = page.url
		page_match = re.search(r'[?&]page=(\d+)', current_url)
		if page_match:
			current_page_num = int(page_match.group(1))
			pagination["current_page"] = current_page_num
			# If we're on page > 1, there might be more pages
			if current_page_num > 1:
				pagination["has_prev"] = True
		
	except Exception as e:
		logging.debug(f"Could not extract pagination info: {e}")
	
	return pagination

def calculate_profit(item_subtotal: str, price: str, quantity: str) -> str:
	"""
	Calculate profit for an order.
	Formula: profit = (1-0.15) * item_subtotal * quantity - 3 - 0.5 - 0.5 - 9 - price*quantity
	Simplified: profit = 0.85 * item_subtotal * quantity - 13 - (price * quantity)
	
	Args:
		item_subtotal: Item subtotal as string (may contain $, commas)
		price: Price per unit as string (may contain $, commas)
		quantity: Quantity as string
	
	Returns:
		Profit as string (formatted to 2 decimal places), or empty string if calculation fails
	"""
	try:
		# Parse item_subtotal (remove $, commas, whitespace)
		item_subtotal_str = str(item_subtotal).strip().replace('$', '').replace(',', '').strip()
		if not item_subtotal_str:
			return ""
		item_subtotal_val = float(item_subtotal_str)
		
		# Parse price (remove $, commas, whitespace)
		price_str = str(price).strip().replace('$', '').replace(',', '').strip()
		if not price_str:
			# If price is missing, we cannot calculate profit - return empty string
			return ""
		price_val = float(price_str)
		
		# Parse quantity
		quantity_str = str(quantity).strip()
		if not quantity_str:
			quantity_val = 1.0  # Default to 1 if missing
		else:
			quantity_val = float(quantity_str)
		
		# Calculate profit: (1-0.15) * item_subtotal * quantity - 3 - 0.5 - 0.5 - 9 - price*quantity
		# Simplified: 0.85 * item_subtotal * quantity - 13 - (price * quantity)
		profit = 0.85 * item_subtotal_val * quantity_val - 13 - (price_val * quantity_val)
		
		# Format to 2 decimal places
		return f"{profit:.2f}"
		
	except (ValueError, TypeError) as e:
		logging.debug(f"Error calculating profit: {e}. item_subtotal={item_subtotal}, price={price}, quantity={quantity}")
		return ""

def output_unmatched_asins(unmatched_asins: set):
	"""
	Output unmatched ASINs (not found in Google Sheet) to a CSV file with scraping date.
	"""
	if not unmatched_asins:
		return
	
	import os
	from datetime import datetime
	
	# Get current date/time for filename and content
	scraping_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
	date_for_filename = datetime.now().strftime('%Y%m%d_%H%M%S')
	
	# Create filename: unmatched_asins_YYYYMMDD_HHMMSS.csv
	script_dir = os.path.dirname(os.path.abspath(__file__))
	output_filename = os.path.join(script_dir, f"unmatched_asins_{date_for_filename}.csv")
	
	try:
		# Write CSV file with header
		with open(output_filename, 'w', encoding='utf-8', newline='') as f:
			# Write header
			f.write("ASIN,Scraping Date\n")
			# Write each unmatched ASIN
			for asin in sorted(unmatched_asins):  # Sort for easier reading
				f.write(f"{asin},{scraping_date}\n")
		
		logging.info(f"Unmatched ASINs ({len(unmatched_asins)}) written to: {output_filename}")
		logging.info(f"Scraping date: {scraping_date}")
	except Exception as e:
		logging.error(f"Error writing unmatched ASINs to file: {e}")

def scrape_all_orders(context: BrowserContext, order_type: str = "unshipped") -> list:
	"""
	Scrape all orders from the specified order type page.
	Handles pagination automatically.
	Saves data incrementally after each page to preserve progress.
	Args:
		context: Browser context for navigation
		order_type: Type of orders to scrape ("unshipped", "pending", "canceled", "shipped")
	Returns:
		List of scraped orders
	"""
	if order_type not in ORDER_TYPE_URLS:
		logging.error(f"Invalid order type: {order_type}. Must be one of: {list(ORDER_TYPE_URLS.keys())}")
		return []
	
	page = context.new_page()
	all_orders = []
	unmatched_asins = set()  # Track ASINs not found in Google Sheet
	
	# Get collection name for this order type
	collection_name = ORDER_TYPE_COLLECTIONS.get(order_type, config.MONGODB_COLLECTION_NAME)
	
	# Initialize MongoDB connection once (reuse for all pages)
	mongodb_collection = None
	mongodb_client = None
	if config.MONGODB_ENABLED:
		mongodb_collection, mongodb_client = get_mongodb_collection(collection_name)
		if mongodb_collection is not None:
			logging.info(f"MongoDB connection established for {order_type} orders (collection: {collection_name}).")
	
	# Note: Google Sheets is only used for product lookup (ASIN -> SOURCE mapping)
	# Orders are saved only to MongoDB
	
	try:
		# Navigate to orders page for the specified type (already sorted by ship-by date descending)
		if not navigate_to_orders_page(page, order_type):
			logging.error(f"Failed to navigate to {order_type} orders page.")
			return all_orders
		
		current_page = 1
		max_pages = 1000  # Safety limit
		seen_order_numbers = set()  # Track orders we've already processed to avoid duplicates
		
		while current_page <= max_pages:
			try:
				logging.info(f"Scraping page {current_page}...")
				
				# Extract orders from current page
				page_orders = extract_orders_from_page(page)
				
				# Filter out duplicate orders (orders we've already seen on previous pages)
				unique_page_orders = []
				duplicate_count = 0
				for order in page_orders:
					order_number = order.get('order_number')
					if order_number and order_number not in seen_order_numbers:
						unique_page_orders.append(order)
						seen_order_numbers.add(order_number)
					elif order_number:
						duplicate_count += 1
						logging.debug(f"Skipping duplicate order {order_number} on page {current_page}")
				
				if duplicate_count > 0:
					logging.warning(f"Page {current_page}: Found {duplicate_count} duplicate orders (already processed). Processing {len(unique_page_orders)} unique orders.")
				
				page_orders = unique_page_orders
				logging.info(f"Page {current_page}: Found {len(page_orders)} unique orders. Extracting customer info...")
				
				# Get product lookup worksheet connection (reuse for all orders on this page)
				product_lookup_worksheet = None
				product_lookup_client = None
				if config.GOOGLE_SHEETS_ENABLED:
					product_lookup_worksheet, product_lookup_client = get_product_lookup_worksheet()
				
				# Extract customer info and product info for each order
				for order in page_orders:
					order_number = order.get('order_number', '')
					
					# Extract customer information from order detail page
					try:
						logging.info(f"Extracting customer info for order {order_number} from order page...")
						customer_info = extract_customer_info(context, order_number)
						order['customer_name'] = customer_info.get('customer_name', '')
						order['address'] = customer_info.get('address', '')
						order['city'] = customer_info.get('city', '')
						order['state'] = customer_info.get('state', '')
						order['zip_code'] = customer_info.get('zip_code', '')
					except Exception as e:
						logging.error(f"Error extracting customer info for order {order_number}: {e}")
						order['customer_name'] = ""
						order['address'] = ""
						order['city'] = ""
						order['state'] = ""
						order['zip_code'] = ""
					
					# Look up product info (price, item_subtotal, and buy_place) from Google Sheet using ASIN
					asin = order.get('asin', '').strip()
					if asin:
						try:
							product_info = get_product_info_from_sheet(context, asin, product_lookup_worksheet, product_lookup_client)
							order['buy_place'] = product_info.get('buy_place', '')
							order['price'] = product_info.get('price', '')
							
							# Get item_subtotal from Google Sheet
							sheet_item_subtotal = product_info.get('item_subtotal', '').strip()
							
							# Check if ASIN was found in sheet (if any value is non-empty, ASIN was found)
							asin_found_in_sheet = bool(sheet_item_subtotal or order['price'] or order['buy_place'])
							
							if asin_found_in_sheet:
								# ASIN was found in sheet - use item_subtotal from sheet (even if empty)
								order['item_subtotal'] = sheet_item_subtotal
								if sheet_item_subtotal:
									logging.info(f"Using item_subtotal from Google Sheet for ASIN {asin}: ${sheet_item_subtotal}")
								else:
									logging.debug(f"ASIN {asin} found in sheet but item_subtotal is empty")
							else:
								# ASIN not found in Google Sheet - set item_subtotal to empty
								order['item_subtotal'] = ""
								logging.debug(f"ASIN {asin} not found in Google Sheet - setting item_subtotal to empty")
							
							if order['price']:
								logging.info(f"Found price from Google Sheet for ASIN {asin}: ${order['price']}")
							if order['buy_place']:
								logging.info(f"Found buy_place for ASIN {asin}: {order['buy_place'][:50]}...")
							
							# Track unmatched ASINs if ASIN was not found in sheet
							if not asin_found_in_sheet:
								# ASIN not found in Google Sheet - track it
								unmatched_asins.add(asin)
								logging.debug(f"ASIN {asin} not found in Google Sheet - tracking as unmatched")
						except Exception as e:
							logging.error(f"Error looking up product info for ASIN {asin}: {e}")
							order['buy_place'] = ""
							order['price'] = ""
							# If lookup failed, set item_subtotal to empty (ASIN not found/error)
							order['item_subtotal'] = ""
							# If ASIN exists but lookup failed, track it as unmatched
							if asin:
								unmatched_asins.add(asin)
					else:
						order['buy_place'] = ""
						order['price'] = ""
						# If no ASIN, set item_subtotal to empty
						order['item_subtotal'] = ""
					
					# Calculate profit for this order
					item_subtotal = order.get('item_subtotal', '')
					price = order.get('price', '')
					quantity = order.get('quantity', '')
					profit = calculate_profit(item_subtotal, price, quantity)
					order['profit'] = profit
					if profit:
						logging.debug(f"Calculated profit for order {order.get('order_number', '')}: ${profit}")
				
				all_orders.extend(page_orders)
				logging.info(f"Page {current_page}: Processed {len(page_orders)} orders. Total so far: {len(all_orders)}")
				
				# Save incrementally after each page (preserve progress)
				if page_orders:
					try:
						# Save to MongoDB incrementally
						if mongodb_collection is not None:
							save_orders_to_mongodb(page_orders, mongodb_collection, mongodb_client)
							logging.info(f"Page {current_page}: Data saved incrementally to MongoDB.")
					except Exception as e:
						logging.error(f"Error saving data incrementally to MongoDB for page {current_page}: {e}")
						# Continue scraping even if save fails
					
				
				# Get pagination info
				pagination = get_pagination_info(page)
				logging.info(f"Pagination: Page {pagination['current_page']} of {pagination['total_pages']}")
				
				# Check if there are more orders on this page or next page
				# If we got 0 orders and we're past page 1, we're done
				if len(page_orders) == 0 and current_page > 1:
					logging.info("No orders found on this page. Scraping complete.")
					break
				
				# Check if there's a next page
				has_next = pagination.get('has_next', False)
				
				# Also check if we got orders (if we got orders, there might be more pages)
				# If no orders and no explicit next button, we're done
				if len(page_orders) == 0 and not has_next:
					logging.info("No more orders and no next page. Scraping complete.")
					break
				
				# If we have orders but pagination says no next, try one more page to be sure
				if len(page_orders) > 0 and not has_next:
					logging.info("Pagination indicates no next page, but will try one more page to verify...")
				
				# Navigate to next page (maintain sort parameter - use same as first page)
				current_page += 1
				base_url = ORDER_TYPE_URLS[order_type]
				next_url = f"{base_url}?sort={SORT_PARAMETER}&page={current_page}"
				logging.info(f"Navigating to page {current_page}: {next_url}")
				
				try:
					page.goto(next_url, timeout=60000)
					page.wait_for_load_state("networkidle", timeout=30000)
					page.wait_for_timeout(3000)
					
					# After navigation, check if we're still on a valid orders page
					# If URL changed or we're redirected, we might be done
					if order_type not in page.url.lower():
						logging.info("Redirected away from orders page. Scraping complete.")
						break
				except Exception as e:
					logging.error(f"Error navigating to page {current_page}: {e}")
					# Save what we have before breaking
					if all_orders:
						try:
							if mongodb_collection is not None:
								save_orders_to_mongodb(all_orders, mongodb_collection, mongodb_client)
						except:
							pass
					break
					
			except KeyboardInterrupt:
				logging.warning("Scraping interrupted by user. Saving progress...")
				# Output unmatched ASINs before exiting
				if unmatched_asins:
					output_unmatched_asins(unmatched_asins)
				# Save what we have before exiting
				if all_orders:
					try:
						if mongodb_collection is not None:
							save_orders_to_mongodb(all_orders, mongodb_collection, mongodb_client)
							logging.info(f"Progress saved to MongoDB: {len(all_orders)} orders preserved.")
					except Exception as e:
						logging.error(f"Error saving progress to MongoDB: {e}")
				raise
			except Exception as e:
				logging.error(f"Error on page {current_page}: {e}")
				# Save what we have before continuing/breaking
				if page_orders:
					try:
						if mongodb_collection is not None:
							save_orders_to_mongodb(page_orders, mongodb_collection, mongodb_client)
					except:
						pass
				# Continue to next page or break on critical error
				if "navigation" in str(e).lower() or "timeout" in str(e).lower():
					break
		
		order_type_display = order_type.capitalize()
		logging.info(f"{order_type_display} orders scraping complete. Total orders scraped: {len(all_orders)}")
		
		# Output unmatched ASINs to file
		if unmatched_asins:
			output_unmatched_asins(unmatched_asins)
		
		return all_orders
		
	except Exception as e:
		logging.error(f"Error scraping orders: {e}")
		# Output unmatched ASINs even if there was an error
		if unmatched_asins:
			output_unmatched_asins(unmatched_asins)
		# Final save attempt
		if all_orders:
			try:
				if mongodb_collection is not None:
					save_orders_to_mongodb(all_orders, mongodb_collection, mongodb_client)
					logging.info(f"Final save completed: {len(all_orders)} orders preserved in MongoDB.")
			except Exception as save_error:
				logging.error(f"Error in final MongoDB save: {save_error}")
		return all_orders
	finally:
		# Close MongoDB connection if we opened it
		if mongodb_client is not None:
			try:
				mongodb_client.close()
			except:
				pass
		page.close()

def scrape_all_order_types(context: BrowserContext) -> dict:
	"""
	Scrape all order types sequentially: unshipped, pending, canceled, shipped.
	Each order type is saved to its own MongoDB collection.
	Returns a dictionary with order type as key and list of orders as value.
	"""
	order_types = ["unshipped", "pending", "canceled", "shipped"]
	all_results = {}
	
	for order_type in order_types:
		try:
			order_type_display = order_type.capitalize()
			logging.info(f"\n{'='*60}")
			logging.info(f"Starting to scrape {order_type_display} orders...")
			logging.info(f"{'='*60}")
			
			orders = scrape_all_orders(context, order_type)
			all_results[order_type] = orders
			
			logging.info(f"\n{order_type_display} orders scraping completed: {len(orders)} orders scraped.")
			
		except Exception as e:
			logging.error(f"Error scraping {order_type} orders: {e}")
			all_results[order_type] = []
			# Continue with next order type even if one fails
			continue
	
	# Summary
	logging.info(f"\n{'='*60}")
	logging.info("SCRAPING SUMMARY")
	logging.info(f"{'='*60}")
	total_orders = 0
	for order_type, orders in all_results.items():
		count = len(orders)
		total_orders += count
		logging.info(f"{order_type.capitalize()}: {count} orders")
	logging.info(f"Total: {total_orders} orders across all types")
	logging.info(f"{'='*60}\n")
	
	return all_results

def get_mongodb_collection(collection_name: str = None):
	"""
	Get MongoDB collection with connection handling.
	Args:
		collection_name: Name of the collection to use. If None, uses config.MONGODB_COLLECTION_NAME.
	Returns (collection, client) tuple or (None, None) on error.
	"""
	if not config.MONGODB_ENABLED:
		return None, None
	
	if not MONGODB_AVAILABLE:
		return None, None
	
	try:
		client = MongoClient(config.MONGODB_CONNECTION_STRING, serverSelectionTimeoutMS=5000)
		client.admin.command('ping')
		db = client[config.MONGODB_DATABASE_NAME]
		
		# Use provided collection name or default from config
		if collection_name is None:
			collection_name = config.MONGODB_COLLECTION_NAME
		
		collection = db[collection_name]
		
		# Create index on order_number for faster lookups and to prevent duplicates
		try:
			collection.create_index("order_number", unique=True)
		except Exception as e:
			logging.debug(f"Index creation note: {e}")
		
		return collection, client
	except Exception as e:
		logging.warning(f"Could not connect to MongoDB: {e}")
		return None, None

def parse_order_date(order_date_str: str) -> datetime:
	"""
	Parse order date string to datetime object.
	Handles formats like "8/7/2023 1:40 PM PDT" or "1/3/2026 7:11 AM PST"
	Returns datetime object or None if parsing fails.
	"""
	if not order_date_str or not order_date_str.strip():
		return None
	
	try:
		# Try to parse various date formats
		date_formats = [
			"%m/%d/%Y %I:%M %p %Z",  # 8/7/2023 1:40 PM PDT
			"%m/%d/%Y %I:%M %p",     # 8/7/2023 1:40 PM
			"%m/%d/%Y",              # 8/7/2023
			"%d/%m/%Y %I:%M %p %Z",  # Alternative format
			"%d/%m/%Y %I:%M %p",
			"%d/%m/%Y",
		]
		
		for fmt in date_formats:
			try:
				return datetime.strptime(order_date_str.strip(), fmt)
			except ValueError:
				continue
		
		# If all formats fail, try to extract just the date part
		date_match = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', order_date_str)
		if date_match:
			month, day, year = date_match.groups()
			return datetime(int(year), int(month), int(day))
		
		return None
	except Exception as e:
		logging.debug(f"Error parsing order date '{order_date_str}': {e}")
		return None

def get_daily_period_key(order_datetime: datetime) -> str:
	"""
	Get daily period key for an order.
	Daily period: 3:00 AM to 3:00 AM next day.
	Returns date string in format "YYYY-MM-DD" representing the day the order belongs to.
	"""
	if not order_datetime:
		return None
	
	# If order time is before 3:00 AM, it belongs to the previous day's period
	if order_datetime.hour < 3:
		# Subtract one day
		period_date = order_datetime.date() - timedelta(days=1)
	else:
		period_date = order_datetime.date()
	
	return period_date.strftime("%Y-%m-%d")

def get_weekly_period_key(order_datetime: datetime) -> str:
	"""
	Get weekly period key for an order.
	Week starts on the day of the first order in that week (based on daily period).
	Returns string in format "YYYY-WW" where WW is week number.
	"""
	if not order_datetime:
		return None
	
	# Get the daily period date first
	if order_datetime.hour < 3:
		period_date = order_datetime.date() - timedelta(days=1)
	else:
		period_date = order_datetime.date()
	
	# Get ISO week (Monday as first day of week)
	year, week, _ = period_date.isocalendar()
	return f"{year}-W{week:02d}"

def get_monthly_period_key(order_datetime: datetime) -> str:
	"""
	Get monthly period key for an order.
	Returns string in format "YYYY-MM".
	"""
	if not order_datetime:
		return None
	
	# Get the daily period date first
	if order_datetime.hour < 3:
		period_date = order_datetime.date() - timedelta(days=1)
	else:
		period_date = order_datetime.date()
	
	return period_date.strftime("%Y-%m")

def get_yearly_period_key(order_datetime: datetime) -> str:
	"""
	Get yearly period key for an order.
	Returns string in format "YYYY".
	"""
	if not order_datetime:
		return None
	
	# Get the daily period date first
	if order_datetime.hour < 3:
		period_date = order_datetime.date() - timedelta(days=1)
	else:
		period_date = order_datetime.date()
	
	return period_date.strftime("%Y")

def update_profit_summaries(orders: list, client=None):
	"""
	Update profit summaries in daily, weekly, monthly, and yearly collections.
	Only processes orders that have profit values.
	"""
	if not config.MONGODB_ENABLED:
		return
	
	if not MONGODB_AVAILABLE:
		return
	
	# Use provided client or create new connection
	close_connection = False
	if client is None:
		_, client = get_mongodb_collection()
		if client is None:
			return
		close_connection = True
	
	try:
		# Get database
		db = client[config.MONGODB_DATABASE_NAME]
		
		# Get collections for profit summaries
		daily_collection = db["daily_profit"]
		weekly_collection = db["weekly_profit"]
		monthly_collection = db["monthly_profit"]
		yearly_collection = db["yearly_profit"]
		
		# Create indexes on period_key for faster lookups
		daily_collection.create_index("period_key", unique=True)
		weekly_collection.create_index("period_key", unique=True)
		monthly_collection.create_index("period_key", unique=True)
		yearly_collection.create_index("period_key", unique=True)
		
		# Process each order
		for order in orders:
			profit_str = order.get('profit', '').strip()
			if not profit_str:
				# Skip orders without profit
				continue
			
			try:
				profit = float(profit_str)
			except (ValueError, TypeError):
				# Skip invalid profit values
				continue
			
			order_date_str = order.get('order_date', '')
			if not order_date_str:
				# Skip orders without date
				continue
			
			# Parse order date
			order_datetime = parse_order_date(order_date_str)
			if not order_datetime:
				# Skip if date parsing failed
				continue
			
			# Get period keys
			daily_key = get_daily_period_key(order_datetime)
			weekly_key = get_weekly_period_key(order_datetime)
			monthly_key = get_monthly_period_key(order_datetime)
			yearly_key = get_yearly_period_key(order_datetime)
			
			if not all([daily_key, weekly_key, monthly_key, yearly_key]):
				continue
			
			# Update daily profit
			if daily_key:
				daily_collection.update_one(
					{"period_key": daily_key},
					{
						"$inc": {"total_profit": profit, "order_count": 1},
						"$set": {"last_updated": datetime.now()}
					},
					upsert=True
				)
			
			# Update weekly profit
			if weekly_key:
				weekly_collection.update_one(
					{"period_key": weekly_key},
					{
						"$inc": {"total_profit": profit, "order_count": 1},
						"$set": {"last_updated": datetime.now()}
					},
					upsert=True
				)
			
			# Update monthly profit
			if monthly_key:
				monthly_collection.update_one(
					{"period_key": monthly_key},
					{
						"$inc": {"total_profit": profit, "order_count": 1},
						"$set": {"last_updated": datetime.now()}
					},
					upsert=True
				)
			
			# Update yearly profit
			if yearly_key:
				yearly_collection.update_one(
					{"period_key": yearly_key},
					{
						"$inc": {"total_profit": profit, "order_count": 1},
						"$set": {"last_updated": datetime.now()}
					},
					upsert=True
				)
		
		logging.info("Profit summaries updated for daily, weekly, monthly, and yearly periods.")
		
	except Exception as e:
		logging.error(f"Error updating profit summaries: {e}")
	finally:
		if close_connection and client:
			try:
				client.close()
			except:
				pass

def save_orders_to_mongodb(orders: list, collection=None, client=None):
	"""
	Save scraped orders to MongoDB database.
	Can use existing collection/client or create new connection.
	"""
	if not config.MONGODB_ENABLED:
		return False
	
	if not MONGODB_AVAILABLE:
		return False
	
	# Use provided connection or create new one
	close_connection = False
	if collection is None or client is None:
		collection, client = get_mongodb_collection()
		if collection is None:
			return False
		close_connection = True
	
	try:
		inserted_count = 0
		updated_count = 0
		skipped_count = 0
		
		for order in orders:
			try:
				# Add timestamp to each order
				order['scraped_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
				
				order_number = order.get("order_number")
				if not order_number:
					logging.warning(f"Skipping order without order_number: {order}")
					skipped_count += 1
					continue
				
				# Check if order already exists
				existing_order = collection.find_one({"order_number": order_number})
				
				if existing_order:
					# Check if profit changed - if so, we need to update profit summaries
					old_profit_str = existing_order.get('profit', '').strip()
					new_profit_str = order.get('profit', '').strip()
					
					# Update existing order (exclude _id field as it's immutable)
					update_data = {k: v for k, v in order.items() if k != '_id'}
					result = collection.update_one(
						{"order_number": order_number},
						{"$set": update_data}
					)
					if result.modified_count > 0:
						updated_count += 1
						logging.debug(f"Updated existing order: {order_number}")
						
						# If profit changed, update profit summaries
						if old_profit_str != new_profit_str:
							# Create a temporary order list for profit update
							# We'll subtract old profit and add new profit
							profit_update_orders = []
							if old_profit_str:
								try:
									old_profit = float(old_profit_str)
									# Create order with negative profit for subtraction
									old_order = order.copy()
									old_order['profit'] = str(-old_profit)
									profit_update_orders.append(old_order)
								except (ValueError, TypeError):
									pass
							if new_profit_str:
								# Add new profit
								profit_update_orders.append(order)
							
							if profit_update_orders:
								try:
									update_profit_summaries(profit_update_orders, client)
								except Exception as e:
									logging.error(f"Error updating profit summaries for updated order {order_number}: {e}")
					else:
						# Order exists but no changes made
						logging.debug(f"Order {order_number} already exists with same data")
						updated_count += 1  # Count as updated even if no changes
				else:
					# Insert new order
					collection.insert_one(order)
					inserted_count += 1
					logging.debug(f"Inserted new order: {order_number}")
					# Track for profit calculation (only if profit exists)
					if order.get('profit', '').strip():
						try:
							update_profit_summaries([order], client)
						except Exception as e:
							logging.error(f"Error updating profit summaries for new order {order_number}: {e}")
			except Exception as e:
				logging.error(f"Error saving order {order.get('order_number', 'unknown')}: {e}")
				skipped_count += 1
		
		logging.info(f"MongoDB save: {inserted_count} inserted, {updated_count} updated, {skipped_count} skipped")
		
		if close_connection:
			client.close()
		return True
		
	except Exception as e:
		logging.error(f"Error saving orders to MongoDB: {e}")
		if close_connection and client:
			try:
				client.close()
			except:
				pass
		return False

def get_google_sheets_client():
	"""
	Get Google Sheets client with authentication.
	Returns (worksheet, client) tuple or (None, None) on error.
	"""
	if not config.GOOGLE_SHEETS_ENABLED:
		return None, None
	
	if not GOOGLE_SHEETS_AVAILABLE:
		return None, None
	
	if not config.GOOGLE_SHEETS_SPREADSHEET_ID:
		logging.warning("Google Sheets Spreadsheet ID not configured.")
		return None, None
	
	try:
		# Authenticate using service account
		scope = [
			"https://spreadsheets.google.com/feeds",
			"https://www.googleapis.com/auth/drive"
		]
		
		# Check if credentials file exists
		import os
		credentials_path = config.GOOGLE_SHEETS_CREDENTIALS_FILE
		
		# Convert to absolute path if relative
		if not os.path.isabs(credentials_path):
			# Get the directory where app.py is located
			script_dir = os.path.dirname(os.path.abspath(__file__))
			credentials_path = os.path.join(script_dir, credentials_path)
		
		logging.info(f"Looking for credentials file at: {credentials_path}")
		
		if not os.path.exists(credentials_path):
			logging.error(f"Google Sheets credentials file not found: {credentials_path}")
			logging.error("Please download your service account JSON file and save it as 'credentials.json' in the project folder.")
			return None, None
		
		# Check if it's actually a file (not a directory)
		if not os.path.isfile(credentials_path):
			logging.error(f"Path exists but is not a file: {credentials_path}")
			return None, None
		
		# Check file permissions
		if not os.access(credentials_path, os.R_OK):
			logging.error(f"Cannot read credentials file (permission denied): {credentials_path}")
			logging.error("Please check file permissions. Right-click the file → Properties → Security")
			return None, None
		
		logging.info(f"Found credentials file. Attempting to load...")
		
		# Load and validate credentials JSON first to fix any formatting issues
		try:
			with open(credentials_path, 'r', encoding='utf-8') as f:
				credentials_data = json.load(f)
			
			# Validate required fields
			required_fields = ['type', 'project_id', 'private_key_id', 'private_key', 'client_email']
			missing_fields = [field for field in required_fields if field not in credentials_data]
			if missing_fields:
				logging.error(f"Missing required fields in credentials.json: {', '.join(missing_fields)}")
				return None, None
			
			# Fix private key formatting if needed
			private_key = credentials_data.get('private_key', '')
			if private_key:
				# Remove any extra whitespace and ensure proper newline format
				# The private key should have \n for newlines in JSON
				private_key = private_key.strip()
				# Replace actual newlines with \n if they exist (shouldn't in JSON, but just in case)
				private_key = private_key.replace('\r\n', '\\n').replace('\r', '\\n').replace('\n', '\\n')
				# Ensure it starts and ends with proper markers
				if not private_key.startswith('-----BEGIN'):
					logging.warning("Private key may be malformed - checking format...")
				# Re-escape if needed (JSON should already have escaped newlines)
				# If the key was corrupted, try to reconstruct it
				if '\\n' not in private_key and '\n' in private_key:
					# Has actual newlines but should have escaped ones
					private_key = private_key.replace('\n', '\\n')
				
				credentials_data['private_key'] = private_key
				logging.debug("Private key format validated and cleaned.")
			
			# Create credentials from the validated data
			creds = Credentials.from_service_account_info(credentials_data, scopes=scope)
			
		except json.JSONDecodeError as e:
			logging.error(f"Invalid JSON format in credentials file: {credentials_path}")
			logging.error(f"Error: {str(e)}")
			logging.error("Please ensure credentials.json is a valid JSON file downloaded from Google Cloud Console.")
			return None, None
		except Exception as e:
			# If loading from info fails, try the file method as fallback
			logging.warning(f"Could not load credentials from JSON data, trying file method: {e}")
			try:
				creds = Credentials.from_service_account_file(credentials_path, scopes=scope)
			except Exception as file_error:
				# Check if it's the base64 error
				if 'base64' in str(file_error).lower() or 'binascii' in str(type(file_error).__name__).lower():
					logging.error("Private key in credentials.json is malformed (invalid base64 encoding).")
					logging.error("This usually happens when the private key was corrupted during copy/paste.")
					logging.error("Solution:")
					logging.error("1. Go to Google Cloud Console → IAM & Admin → Service Accounts")
					logging.error("2. Find your service account and click 'Edit'")
					logging.error("3. Go to 'Keys' tab → 'Add Key' → 'Create new key'")
					logging.error("4. Download the new JSON file and replace credentials.json")
					logging.error("5. Make sure you copy the ENTIRE file without any modifications")
					return None, None
				else:
					raise file_error
		except PermissionError as e:
			logging.error(f"Permission error when reading credentials file: {credentials_path}")
			logging.error(f"Error: {str(e) if str(e) else 'File may be locked or inaccessible'}")
			logging.error("Possible causes:")
			logging.error("1. File is open in another program (close it)")
			logging.error("2. Antivirus is blocking access")
			logging.error("3. File is in a protected location")
			logging.error("4. Insufficient user permissions")
			return None, None
		client = gspread.authorize(creds)
		
		# Open the spreadsheet
		spreadsheet = client.open_by_key(config.GOOGLE_SHEETS_SPREADSHEET_ID)
		
		# Get or create the worksheet
		try:
			worksheet = spreadsheet.worksheet(config.GOOGLE_SHEETS_WORKSHEET_NAME)
		except gspread.exceptions.WorksheetNotFound:
			# Create worksheet if it doesn't exist
			logging.info(f"Worksheet '{config.GOOGLE_SHEETS_WORKSHEET_NAME}' not found. Creating it...")
			worksheet = spreadsheet.add_worksheet(
				title=config.GOOGLE_SHEETS_WORKSHEET_NAME,
				rows=1000,
				cols=20
			)
		
		logging.info("Google Sheets connection established.")
		return worksheet, client
		
	except FileNotFoundError as e:
		logging.error(f"Google Sheets credentials file not found: {credentials_path}")
		logging.error("Please download your service account JSON file and save it as 'credentials.json' in the project folder.")
		return None, None
	except PermissionError as e:
		logging.error(f"Permission denied when accessing credentials file: {credentials_path}")
		logging.error(f"Error details: {str(e) if str(e) else 'No additional details'}")
		logging.error("Please check:")
		logging.error("1. The file is not locked by another program")
		logging.error("2. You have read permissions for the file")
		logging.error("3. The file path is correct")
		return None, None
	except gspread.exceptions.SpreadsheetNotFound:
		logging.error(f"Google Spreadsheet not found. Check if the Spreadsheet ID is correct: {config.GOOGLE_SHEETS_SPREADSHEET_ID}")
		logging.error("Also make sure the spreadsheet is shared with the service account email from credentials.json")
		return None, None
	except gspread.exceptions.APIError as e:
		logging.error(f"Google Sheets API error: {e}")
		logging.error("This might be due to:")
		logging.error("1. Spreadsheet not shared with service account")
		logging.error("2. Google Sheets API not enabled in Google Cloud Console")
		logging.error("3. Invalid credentials.json file")
		return None, None
	except json.JSONDecodeError as e:
		logging.error(f"Invalid JSON format in credentials file: {credentials_path}")
		logging.error(f"Error: {str(e)}")
		logging.error("Please ensure credentials.json is a valid JSON file downloaded from Google Cloud Console.")
		return None, None
	except Exception as e:
		import traceback
		import binascii
		error_details = str(e) if str(e) else "No error message available"
		error_type = type(e).__name__
		
		# Check for base64/binascii errors (malformed private key)
		if 'base64' in error_details.lower() or 'binascii' in error_type.lower() or isinstance(e, binascii.Error):
			logging.error("Private key in credentials.json is malformed (invalid base64 encoding).")
			logging.error("This usually happens when the private key was corrupted during copy/paste.")
			logging.error("Solution:")
			logging.error("1. Go to Google Cloud Console → IAM & Admin → Service Accounts")
			logging.error("2. Find your service account and click on it")
			logging.error("3. Go to 'Keys' tab → 'Add Key' → 'Create new key'")
			logging.error("4. Select 'JSON' format and download")
			logging.error("5. Replace your credentials.json file with the new downloaded file")
			logging.error("6. Make sure you copy the ENTIRE file without any modifications or truncation")
			logging.error("7. Do NOT open and re-save the file in a text editor (this can corrupt the private key)")
			return None, None
		
		logging.error(f"Could not connect to Google Sheets: {error_type}: {error_details}")
		logging.error("Full error details:")
		logging.error(traceback.format_exc())
		logging.error("Please check:")
		logging.error("1. credentials.json file exists and is valid JSON")
		logging.error("2. Spreadsheet is shared with service account email")
		logging.error("3. Google Sheets API is enabled in Google Cloud Console")
		return None, None

def get_product_lookup_worksheet(client=None):
	"""
	Get the product lookup worksheet (Sheet1) for ASIN -> SOURCE mapping.
	Returns (worksheet, client) tuple or (None, None) on error.
	"""
	if not config.GOOGLE_SHEETS_ENABLED:
		return None, None
	
	if not GOOGLE_SHEETS_AVAILABLE:
		return None, None
	
	if not config.GOOGLE_SHEETS_SPREADSHEET_ID:
		return None, None
	
	# If client is provided, use it; otherwise create new connection
	if client is None:
		_, client = get_google_sheets_client()
		if client is None:
			return None, None
	
	try:
		# Open the spreadsheet
		spreadsheet = client.open_by_key(config.GOOGLE_SHEETS_SPREADSHEET_ID)
		
		# Get or create the product lookup worksheet
		try:
			worksheet = spreadsheet.worksheet(config.GOOGLE_SHEETS_PRODUCT_WORKSHEET_NAME)
		except gspread.exceptions.WorksheetNotFound:
			logging.warning(f"Product lookup worksheet '{config.GOOGLE_SHEETS_PRODUCT_WORKSHEET_NAME}' not found.")
			return None, client
		
		return worksheet, client
	except Exception as e:
		logging.error(f"Error getting product lookup worksheet: {e}")
		return None, client

def get_product_info_from_sheet(context: BrowserContext, asin: str, worksheet=None, client=None) -> dict:
	"""
	Search Google Sheet for ASIN and return product information.
	Google Sheet structure:
	- Column A = ASIN
	- Column B = Price
	- Column C = Item Subtotal
	- Column D = SOURCE (buy_place) URL (optional)
	
	Returns dict with 'buy_place', 'price', and 'item_subtotal' keys, or empty strings if not found.
	No longer navigates to product pages - all data comes from Google Sheet.
	"""
	if not asin or not asin.strip():
		return {'buy_place': '', 'price': '', 'item_subtotal': ''}
	
	if not config.GOOGLE_SHEETS_ENABLED:
		return {'buy_place': '', 'price': '', 'item_subtotal': ''}
	
	if not GOOGLE_SHEETS_AVAILABLE:
		return {'buy_place': '', 'price': '', 'item_subtotal': ''}
	
	# Use provided worksheet/client or get product lookup worksheet
	if worksheet is None or client is None:
		worksheet, client = get_product_lookup_worksheet()
		if worksheet is None:
			logging.debug(f"Could not access product lookup sheet for ASIN: {asin}")
			return {'buy_place': '', 'price': '', 'item_subtotal': ''}
	
	try:
		# Get all values from the sheet
		all_values = worksheet.get_all_values()
		
		if len(all_values) < 2:  # Less than header + 1 row
			logging.debug(f"No data found in product sheet for ASIN lookup: {asin}")
			return {'buy_place': '', 'price': '', 'item_subtotal': ''}
		
		# Find header row to identify column positions
		# Column A = ASIN, Column B = Price, Column C = Item Subtotal, Column D = SOURCE
		header_row = all_values[0]
		asin_col_idx = None
		price_col_idx = None
		item_subtotal_col_idx = None
		source_col_idx = None
		
		# Try to find ASIN column (could be "ASIN", "Asin", or column A)
		for idx, header in enumerate(header_row):
			if 'asin' in header.lower() or idx == 0:  # Column A is typically ASIN
				if asin_col_idx is None:
					asin_col_idx = idx
		
		# Try to find Price column (could be "Price", "price", or column B)
		for idx, header in enumerate(header_row):
			if 'price' in header.lower() or idx == 1:  # Column B is Price
				if price_col_idx is None:
					price_col_idx = idx
		
		# Try to find Item Subtotal column (could be "Item Subtotal", "item subtotal", or column C)
		for idx, header in enumerate(header_row):
			header_lower = header.lower()
			if ('item' in header_lower and 'subtotal' in header_lower) or idx == 2:  # Column C is Item Subtotal
				if item_subtotal_col_idx is None:
					item_subtotal_col_idx = idx
		
		# Try to find SOURCE column (could be "SOURCE", "Source", or column D)
		for idx, header in enumerate(header_row):
			if 'source' in header.lower() or idx == 3:  # Column D is typically SOURCE
				if source_col_idx is None:
					source_col_idx = idx
		
		# Default to column positions if not found
		if asin_col_idx is None:
			asin_col_idx = 0  # Column A
		if price_col_idx is None:
			price_col_idx = 1  # Column B
		if item_subtotal_col_idx is None:
			item_subtotal_col_idx = 2  # Column C
		if source_col_idx is None:
			source_col_idx = 3  # Column D
		
		# Search for ASIN in the sheet
		buy_place = ''
		price = ''
		item_subtotal = ''
		
		for row_idx, row in enumerate(all_values[1:], start=2):  # Start from row 2 (skip header)
			if len(row) > asin_col_idx:
				row_asin = str(row[asin_col_idx]).strip().upper()
				if row_asin == asin.upper():
					# Found the ASIN, get all values
					# Get Price from column B
					if len(row) > price_col_idx:
						price = str(row[price_col_idx]).strip()
						# Clean price: remove $, commas, whitespace
						price = price.replace('$', '').replace(',', '').strip()
					
					# Get Item Subtotal from column C
					if len(row) > item_subtotal_col_idx:
						item_subtotal = str(row[item_subtotal_col_idx]).strip()
						# Clean item_subtotal: remove $, commas, whitespace
						item_subtotal = item_subtotal.replace('$', '').replace(',', '').strip()
					
					# Get SOURCE (buy_place) from column D (optional)
					if len(row) > source_col_idx:
						buy_place = str(row[source_col_idx]).strip()
					
					logging.info(f"Found ASIN {asin} in sheet. Price: {price}, Item Subtotal: {item_subtotal}, Buy place: {buy_place[:50] if buy_place else 'N/A'}...")
					break
		
		return {'buy_place': buy_place, 'price': price, 'item_subtotal': item_subtotal}
		
	except Exception as e:
		logging.error(f"Error searching Google Sheet for ASIN {asin}: {e}")
		return {'buy_place': '', 'price': '', 'item_subtotal': ''}

def extract_price_from_url(context: BrowserContext, url: str) -> str:
	"""
	Navigate to product page URL and extract price from the page.
	Supports Walmart and Amazon product pages.
	Returns price as string, or empty string if not found.
	"""
	if not url or not url.strip():
		return ''
	
	url = url.strip()
	price = ''
	product_page = None
	
	try:
		# Create a new page for product navigation
		product_page = context.new_page()
		logging.debug(f"Navigating to product page to extract price: {url[:80]}...")
		
		# Navigate to the product page
		product_page.goto(url, timeout=60000)
		product_page.wait_for_load_state("domcontentloaded", timeout=30000)
		product_page.wait_for_timeout(3000)  # Wait for page to fully load
		
		# Check if product is available for purchase
		# If not available, return "0" immediately
		try:
			page_text = product_page.inner_text("body").lower()
		except:
			page_text = ""
		
		# Check for unavailability indicators
		unavailable_indicators = [
			"not available",
			"no featured offers available",
			"currently unavailable",
			"out of stock",
			"unavailable",
			"cannot be shipped",
			"item cannot be shipped",
		]
		
		is_unavailable = False
		for indicator in unavailable_indicators:
			if indicator in page_text:
				is_unavailable = True
				logging.debug(f"Product marked as unavailable (found '{indicator}'): {url[:80]}...")
				break
		
		# Check for "Add to Cart" button (if missing, product might be unavailable)
		# This is a strong indicator of availability
		if not is_unavailable:
			try:
				# Look for Add to Cart button (various selectors for Amazon and Walmart)
				add_to_cart_selectors = [
					"#add-to-cart-button",
					"input[name='submit.add-to-cart']",
					"button[aria-labelledby*='add-to-cart']",
					"button:has-text('Add to Cart')",
					"button:has-text('Add to cart')",
					"//button[contains(text(), 'Add to Cart')]",
					"//button[contains(text(), 'Add to cart')]",
					"//input[@value='Add to Cart']",
					"//span[contains(text(), 'Add to Cart')]",
					"[data-automation-id='addToCartButton']",  # Walmart
					"button[data-testid='addToCartButton']",  # Walmart
				]
				
				add_to_cart_found = False
				for selector in add_to_cart_selectors:
					try:
						if selector.startswith("//"):
							element = product_page.locator(selector).first
						else:
							element = product_page.locator(selector).first
						
						if element.count() > 0:
							# Check if button is visible and enabled
							if element.is_visible(timeout=1000):
								add_to_cart_found = True
								break
					except:
						continue
				
				if not add_to_cart_found:
					# No Add to Cart button found - likely unavailable
					logging.debug(f"No 'Add to Cart' button found - product may be unavailable: {url[:80]}...")
					is_unavailable = True
			except Exception as e:
				logging.debug(f"Error checking for Add to Cart button: {e}")
		
		# If product is unavailable, return "0"
		if is_unavailable:
			logging.info(f"Product unavailable - returning price as 0: {url[:80]}...")
			return "0"
		
		# Extract price based on the website
		if 'walmart.com' in url.lower():
			# Walmart price selectors (multiple strategies)
			walmart_selectors = [
				"span[itemprop='price']",
				"[data-automation-id='product-price']",
				".price-current",
				".prod-PriceHero .price",
				"[data-testid='price']",
				"span.price",
				".price-display",
				"//span[contains(@class, 'price')]",
				"//*[contains(@data-automation-id, 'price')]",
			]
			
			for selector in walmart_selectors:
				try:
					if selector.startswith("//"):
						# XPath selector
						element = product_page.locator(selector).first
					else:
						# CSS selector
						element = product_page.locator(selector).first
					
					if element.count() > 0:
						price_text = element.inner_text(timeout=2000).strip()
						# Extract price from text (remove $, commas, etc.)
						price_match = re.search(r'[\$]?([\d,]+\.?\d*)', price_text)
						if price_match:
							price = price_match.group(1).replace(',', '')
							logging.debug(f"Found Walmart price: ${price}")
							break
				except:
					continue
		
		elif 'amazon.com' in url.lower() or 'amazon.' in url.lower():
			# Amazon price selectors (multiple strategies)
			amazon_selectors = [
				"span.a-price-whole",
				"#priceblock_ourprice",
				"#priceblock_dealprice",
				".a-price .a-offscreen",
				"span.a-price[data-a-color='price'] .a-offscreen",
				"[data-a-color='price'] .a-offscreen",
				"//span[contains(@class, 'a-price')]//span[contains(@class, 'a-offscreen')]",
				"//span[@id='priceblock_ourprice']",
				"//span[@id='priceblock_dealprice']",
			]
			
			for selector in amazon_selectors:
				try:
					if selector.startswith("//"):
						# XPath selector
						element = product_page.locator(selector).first
					else:
						# CSS selector
						element = product_page.locator(selector).first
					
					if element.count() > 0:
						price_text = element.inner_text(timeout=2000).strip()
						# Extract price from text (remove $, commas, etc.)
						price_match = re.search(r'[\$]?([\d,]+\.?\d*)', price_text)
						if price_match:
							price = price_match.group(1).replace(',', '')
							logging.debug(f"Found Amazon price: ${price}")
							break
				except:
					continue
		
		# Fallback: Search for price pattern in page text
		if not price:
			try:
				# Re-read page text for fallback (we already have it, but get fresh copy)
				page_text_fallback = product_page.inner_text("body")
				# Look for common price patterns
				price_patterns = [
					r'\$([\d,]+\.\d{2})',  # $XX.XX
					r'Price[:\s]+\$?([\d,]+\.\d{2})',  # Price: $XX.XX
					r'[\$]?([\d,]+\.\d{2})',  # XX.XX
				]
				for pattern in price_patterns:
					price_match = re.search(pattern, page_text_fallback, re.IGNORECASE)
					if price_match:
						price = price_match.group(1).replace(',', '')
						logging.debug(f"Found price via fallback pattern: ${price}")
						break
			except:
				pass
		
		# If still no price found and product appears available, return empty string
		# If product was unavailable, we already returned "0" above
		if not price:
			logging.debug(f"Could not extract price from product page: {url[:80]}...")
		
	except Exception as e:
		logging.debug(f"Error extracting price from product page {url[:50]}...: {e}")
	finally:
		# Always close the product page
		if product_page:
			try:
				product_page.close()
			except:
				pass
	
	return price

def save_orders_to_google_sheets(orders: list, worksheet=None, client=None):
	"""
	Save scraped orders to Google Sheets.
	Can use existing worksheet/client or create new connection.
	"""
	if not config.GOOGLE_SHEETS_ENABLED:
		return False
	
	if not GOOGLE_SHEETS_AVAILABLE:
		return False
	
	# Use provided connection or create new one
	close_connection = False
	if worksheet is None or client is None:
		worksheet, client = get_google_sheets_client()
		if worksheet is None:
			return False
		close_connection = True
	
	try:
		# Define column headers (order matters - must match the order of data)
		headers = [
			"Order Number",
			"Order Date",
			"Title",
			"ASIN",
			"Product Link",
			"Quantity",
			"Item Subtotal",
			"Customer Name",
			"Address",
			"City",
			"State",
			"Zip Code",
			"Buy Place",
			"Price",
			"Profit",
			"Scraped At"
		]
		
		# Check if headers exist, if not, add them
		existing_headers = worksheet.row_values(1)
		if not existing_headers or existing_headers != headers:
			worksheet.clear()  # Clear existing data
			worksheet.append_row(headers)  # Add headers
			logging.info("Google Sheets headers initialized.")
		
		inserted_count = 0
		updated_count = 0
		skipped_count = 0
		
		# Get all existing order numbers to check for duplicates
		existing_orders = {}
		try:
			all_values = worksheet.get_all_values()
			if len(all_values) > 1:  # More than just headers
				for row_idx, row in enumerate(all_values[1:], start=2):  # Start from row 2 (skip header)
					if len(row) > 0 and row[0]:  # If order number exists
						existing_orders[row[0]] = row_idx
		except Exception as e:
			logging.debug(f"Could not read existing orders: {e}")
		
		for order in orders:
			try:
				# Add timestamp to each order
				order['scraped_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
				
				order_number = order.get("order_number", "")
				if not order_number:
					logging.warning(f"Skipping order without order_number: {order}")
					skipped_count += 1
					continue
				
				# Prepare row data in the same order as headers
				row_data = [
					order.get("order_number", ""),
					order.get("order_date", ""),
					order.get("title", ""),
					order.get("asin", ""),
					order.get("product_link", ""),
					order.get("quantity", ""),
					order.get("item_subtotal", ""),
					order.get("customer_name", ""),
					order.get("address", ""),
					order.get("city", ""),
					order.get("state", ""),
					order.get("zip_code", ""),
					order.get("buy_place", ""),
					order.get("price", ""),
					order.get("profit", ""),
					order.get("scraped_at", ""),
				]
				
				# Check if order already exists
				if order_number in existing_orders:
					# Update existing row
					row_idx = existing_orders[order_number]
					worksheet.update(f"A{row_idx}:P{row_idx}", [row_data])  # Updated to column P (16 columns including Profit)
					updated_count += 1
					logging.debug(f"Updated existing order in Google Sheets: {order_number}")
				else:
					# Append new row
					worksheet.append_row(row_data)
					inserted_count += 1
					# Update our tracking dict
					existing_orders[order_number] = worksheet.row_count
					logging.debug(f"Inserted new order in Google Sheets: {order_number}")
					
			except Exception as e:
				logging.error(f"Error saving order {order.get('order_number', 'unknown')} to Google Sheets: {e}")
				skipped_count += 1
		
		logging.info(f"Google Sheets save: {inserted_count} inserted, {updated_count} updated, {skipped_count} skipped")
		
		# Note: We don't close the client here as it's stateless
		return True
		
	except Exception as e:
		logging.error(f"Error saving orders to Google Sheets: {e}")
		return False

def main():
	with sync_playwright() as p:
		browser = None
		context = None
		should_close_browser = False
		
		try:
			# Try to reuse existing browser session
			if config.USE_EXISTING_BROWSER:
				try:
					logging.info(f"Attempting to connect to existing Chrome on port {config.REMOTE_DEBUGGING_PORT}...")
					browser = p.chromium.connect_over_cdp(f"http://localhost:{config.REMOTE_DEBUGGING_PORT}")
					# Use the first available context, or create a new one if none exists
					if browser.contexts:
						context = browser.contexts[0]
						logging.info("Connected to existing Chrome browser context.")
					else:
						logging.warning("No contexts found in existing browser. Creating new context...")
						context = browser.new_context()
					should_close_browser = False  # Don't close the existing browser
				except Exception as e:
					logging.error(f"Failed to connect to existing browser: {e}")
					logging.info("Falling back to launching new browser...")
					# Fall through to launch new browser
			
			# Launch new browser if not using existing one
			if browser is None:
				if config.CHROME_USER_DATA_DIR:
					# Use persistent user data directory to maintain session
					# launch_persistent_context returns a context directly, not a browser
					logging.info(f"Launching Chrome with persistent profile: {config.CHROME_USER_DATA_DIR}")
					context = p.chromium.launch_persistent_context(
						user_data_dir=config.CHROME_USER_DATA_DIR,
						headless=False,
						channel="chrome"
					)
					browser = None  # No browser object for persistent context
					should_close_browser = True
				else:
					# Launch new browser normally
					logging.info("Launching new Chrome browser...")
					browser = p.chromium.launch(headless=False, channel="chrome")
					context = browser.new_context()
					should_close_browser = True
			
			# Check if already logged in before attempting login
			if is_logged_in(context):
				logging.info("Using existing login session. Skipping login step.")
			else:
				logging.info("Not logged in. Starting login process...")
				login(context, config.EMAIL, config.PASSWORD)
			
			# Wait a moment to ensure session is fully established
			logging.info("Waiting for session to stabilize...")
			time.sleep(2)
			
			logging.info("Login process completed.")
			
			# Scrape all order types: unshipped, pending, canceled, shipped
			# Data is saved incrementally during scraping (after each page)
			# Each order type is saved to its own MongoDB collection
			logging.info("Starting order scraping process for all order types...")
			logging.info("Note: Data will be saved incrementally after each page to preserve progress.")
			logging.info("Order types: Unshipped, Pending, Canceled, Shipped")
			logging.info("Each order type will be saved to its own MongoDB collection.")
			
			all_results = scrape_all_order_types(context)
			
			# Final summary (data already saved incrementally)
			total_orders = sum(len(orders) for orders in all_results.values())
			if total_orders > 0:
				logging.info(f"Scraping completed. Total orders processed: {total_orders}")
				if config.MONGODB_ENABLED:
					logging.info("All data has been saved incrementally to MongoDB collections:")
					for order_type, orders in all_results.items():
						if orders:
							collection_name = ORDER_TYPE_COLLECTIONS.get(order_type, config.MONGODB_COLLECTION_NAME)
							logging.info(f"  - {order_type.capitalize()}: {len(orders)} orders → collection '{collection_name}'")
			else:
				logging.warning("No orders were scraped.")

		finally:
			logging.info("Exiting...")
			# Only close context/browser if we launched it ourselves
			if should_close_browser:
				try:
					if context:
						context.close()
					if browser:
						browser.close()	
				except Exception as e:
					logging.warning(f"Error closing browser/context: {e}")	
			else:				
				# For existing browser, we don't close it, just log
				logging.info("Leaving existing browser session open.")
	
if __name__ == "__main__":
	logging.basicConfig(
		filename="bot.log",
			level=logging.INFO,
			format='%(asctime)s | %(levelname)s: %(message)s',
		datefmt='%I:%M:%S'
	)
	main()