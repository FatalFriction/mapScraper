import asyncio
from urllib.parse import unquote, quote
import json
import csv
import os
import re
import math
from tqdm import tqdm
import time
from pyppeteer import launch
from pyppeteer_stealth import stealth
import logging

# Configure logging
logging.basicConfig(level=logging.INFO, filename='scraper.log', filemode='a',
                    format='%(asctime)s - %(levelname)s - %(message)s')

# Configure Pyppeteer
os.environ['PYPPETEER_EXECUTABLE_PATH'] = r'C:\Program Files\Chromium\chrome.exe'
os.environ['PYPPETEER_NO_DEFAULT_BROWSER_CHECK'] = '1'

async def search_async(query, lang, country, limit, semaphore, filename, max_retries=5):
    """Async search function with semaphore for rate limiting and retries"""
    result = []
    pagination = 0
    page_count = 0
    max_pages = None
    
    pbar = tqdm(desc=f"Scraping '{query[:30]}'", unit="results", leave=False)
    
    async with semaphore:
        browser = None
        page = None
        try:
            browser = await launch(
                executablePath=r'C:\Program Files\Chromium\chrome.exe',
                headless=False,
                args=['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--disable-gpu'],
                timeout=60000
            )
            page = await browser.newPage()
            await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36')
            await stealth(page)
            
            def log_console(msg):
                logging.debug(f"Browser console: {msg.text}")
            page.on('console', log_console)

            logging.info(f"*** STARTING SCRAPING '{query}' - Browser launched ***")

            while True:
                page_success = False
                for attempt in range(max_retries):
                    try:
                        logging.info(f"--- Page {page_count + 1}/{max_pages or 'unknown'} for '{query}', pagination {pagination}, attempt {attempt + 1} ---")
                        encoded_query = quote(query)
                        url = f'https://www.google.com/localservices/prolist?hl={lang}&gl={country}&ssta=1&q={encoded_query}&oq={encoded_query}&src=2&lci={pagination}'
                        
                        logging.info(f"Navigating to: {url}")
                        await page.goto(url, {'timeout': 60000, 'waitUntil': 'networkidle2'})

                        screenshot_dir = 'screenshots'
                        os.makedirs(screenshot_dir, exist_ok=True)
                        screenshot_path = os.path.join(screenshot_dir, f'{query[:20]}_page_{page_count + 1}.png')
                        await page.screenshot({'path': screenshot_path})
                        logging.info(f"Screenshot: {screenshot_path}")

                        if page_count == 0:
                            pagination_selector = '#yDmH0d > c-wiz > div > div:nth-child(3) > div > div > div.XJInM > div.YhtaGd.aQOEkf > div.jq95K > c-wiz > div > div > div.AIYI7d'
                            pagination_element = await page.querySelector(pagination_selector)
                            if pagination_element:
                                pagination_text = await page.evaluate('(element) => element.textContent', pagination_element)
                                logging.info(f"Pagination: {pagination_text}")
                                match = re.search(r'dari (\d+)', pagination_text)
                                if match:
                                    total_results = int(match.group(1))
                                    max_pages = math.ceil(total_results / 20)
                                    logging.info(f"*** TOTAL: {total_results} results, {max_pages} pages ***")
                                else:
                                    max_pages = None
                            else:
                                logging.warning(f"No pagination element found")

                        script_element = await page.querySelector('#yDmH0d > script:nth-child(12)')
                        if not script_element:
                            logging.error(f"No script at nth-child(12)")
                            raise ValueError("No data script")

                        data_script = await page.evaluate('(element) => element.textContent', script_element)
                        if not data_script:
                            logging.error(f"Empty script content")
                            raise ValueError("Empty data script")

                        data_script = data_script.replace("AF_initDataCallback(", "").replace("'", "").replace("\n", "")[:-2]
                        data_script = data_script.replace("{key:", "{\"key\":").replace(", hash:", ", \"hash\":")
                        data_script = data_script.replace(", data:", ", \"data\":").replace(", sideChannel:", ", \"sideChannel\":")
                        data_script = data_script.replace("\"key\": ds:", "\"key\": \"ds: ").replace(", \"hash\":", "\",\"hash\":")
                        
                        data = json.loads(data_script)
                        places_data = data["data"][1][0]

                        if not places_data:
                            logging.warning(f"No places data on page {page_count + 1}")
                            break

                        for i in range(len(places_data)):
                            place_id = places_data[i][21][0][1][4]
                            
                            obj = {
                                "id": place_id,
                                "url_place": f"https://www.google.com/maps/place/?q=place_id:{place_id}",
                                "title": places_data[i][10][5][1],
                                "category": places_data[i][21][9],
                                "address": "",
                                "phoneNumber": "",
                                "completePhoneNumber": "",
                                "domain": "",
                                "url": "",
                                "coor": "",
                                "stars": "",
                                "reviews": "",
                                "source_query": query
                            }

                            try:
                                obj["phoneNumber"] = places_data[i][10][0][0][1][0][0]
                                obj["completePhoneNumber"] = places_data[i][10][0][0][1][1][0]
                            except (TypeError, IndexError):
                                pass

                            try:
                                obj["domain"] = places_data[i][10][1][1]
                                obj["url"] = places_data[i][10][1][0]
                            except (TypeError, IndexError):
                                pass

                            try:
                                obj["address"] = unquote(places_data[i][10][8][0][2]).split("&daddr=")[1].replace("+", " ")
                            except (TypeError, IndexError):
                                pass

                            try:
                                obj["coor"] = f'{places_data[i][19][0]},{places_data[i][19][1]}'
                            except (TypeError, IndexError):
                                pass

                            try:
                                obj["stars"] = places_data[i][21][3][0]
                                obj["reviews"] = places_data[i][21][3][2]
                            except (TypeError, IndexError):
                                pass
                            
                            result.append(obj)
                            pbar.update(1)
                            pbar.set_postfix({'Total': len(result)})
                            
                            if limit and len(result) >= limit:
                                logging.info(f"*** REACHED LIMIT {limit} - SAVING NOW ***")
                                save_to_csv(result, filename=filename)
                                await browser.close()
                                pbar.close()
                                return result, query

                        page_count += 1
                        pbar.set_description(f"'{query[:25]}' - Page {page_count}/{max_pages or '?'}")

                        if len(places_data) < 20 or (max_pages and page_count >= max_pages):
                            logging.info(f"*** END OF PAGES - SAVING {len(result)} RESULTS ***")
                            break
                        else:
                            pagination += len(places_data)
                            await asyncio.sleep(3.0)
                        
                        page_success = True
                        break

                    except Exception as e:
                        logging.error(f"Page {page_count + 1} attempt {attempt + 1} FAILED: {str(e)}")
                        if attempt < max_retries - 1:
                            await asyncio.sleep(2 ** attempt)
                            continue
                        else:
                            logging.error(f"Max retries reached for page {page_count + 1}")
                            break

                if not page_success:
                    logging.error(f"Failed to load page {page_count + 1} after {max_retries} attempts")
                    break

            logging.info(f"*** FINAL SAVE: {len(result)} results for '{query}' ***")
            save_to_csv(result, filename=filename)
            await browser.close()
            pbar.close()
            logging.info(f"*** COMPLETED '{query}': {len(result)} results, {page_count} pages ***")
            return result, query

        except Exception as e:
            logging.error(f"FATAL ERROR for '{query}': {str(e)}")
            if page:
                await page.close()
            if browser:
                await browser.close()
            pbar.close()
            return [], query

async def search_multiple_async(queries, lang, country, limit, max_concurrent=3, filename="data/output.csv"):
    """Search multiple queries concurrently"""
    semaphore = asyncio.Semaphore(max_concurrent)
    tasks = [search_async(query, lang, country, limit, semaphore, filename) for query in queries]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    all_results = []
    for i, result in enumerate(results):
        if isinstance(result, Exception):
            logging.error(f"Error in query '{queries[i]}': {result}")
            print(f"Error in query '{queries[i]}': {result}")
        else:
            query_results, query = result
            all_results.extend(query_results)
            if query_results:
                logging.info(f"Saving {len(query_results)} results for query '{query}' to {filename}")
                save_to_csv(query_results, filename=filename)
    
    return all_results

def search(query, lang, country, limit, filename="data/output.csv"):
    """Synchronous wrapper"""
    result, query = asyncio.run(search_async(query, lang, country, limit, asyncio.Semaphore(1), filename))
    return result

def search_multiple(queries, lang, country, limit, max_concurrent=3, filename="data/output.csv"):
    """Synchronous wrapper for multiple queries"""
    return asyncio.run(search_multiple_async(queries, lang, country, limit, max_concurrent, filename))

def save_to_csv(data, filename):
    """Save data to CSV - appends unique records using existing headers"""
    if not data:
        logging.warning(f"No data to save to '{filename}'")
        print(f"No data to save to '{filename}'")
        return

    if not isinstance(data, list):
        logging.error(f"Invalid data type for '{filename}': expected list, got {type(data)}")
        print(f"Invalid data type for '{filename}': expected list, got {type(data)}")
        return

    if not all(isinstance(record, dict) for record in data):
        logging.error(f"Invalid data format for '{filename}': expected list of dicts")
        print(f"Invalid data format for '{filename}': expected list of dicts")
        return

    if not filename or not isinstance(filename, str) or not filename.endswith('.csv'):
        logging.error(f"Invalid filename: {filename}")
        print(f"Invalid filename: {filename}")
        return

    logging.info(f"Preparing to save to {filename}")
    os.makedirs(os.path.dirname(filename) or '.', exist_ok=True)

    default_columns = [
        "id", "url_place", "title", "category", "address", 
        "phoneNumber", "completePhoneNumber", "domain", "url", 
        "coor", "stars", "reviews", "source_query"
    ]
    
    file_exists = os.path.exists(filename)
    existing_ids = set()
    columns = default_columns
    
    if file_exists:
        try:
            with open(filename, 'r', newline='', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                if reader.fieldnames:
                    columns = reader.fieldnames
                    for row in reader:
                        if row.get('id'):
                            existing_ids.add(row['id'])
                    logging.info(f"Loaded {len(existing_ids)} existing IDs, columns: {columns}")
                else:
                    logging.warning(f"Empty or invalid CSV file {filename}, using default columns")
        except Exception as e:
            logging.error(f"Error reading {filename}: {str(e)}")
            print(f"Error reading {filename}: {str(e)}")

    new_data = [r for r in data if r.get('id') not in existing_ids]
    if not new_data:
        logging.info(f"No new data for '{filename}'")
        print(f"No new data for '{filename}'")
        return

    prepared_data = [{col: r.get(col, '') for col in columns} for r in new_data]

    try:
        with open(filename, 'a', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            if not file_exists:
                writer.writeheader()
            writer.writerows(prepared_data)
        
        logging.info(f"*** SAVED {len(prepared_data)} NEW RECORDS to {filename} ***")
        print(f"SAVED {len(prepared_data)} NEW RECORDS: {filename}")
    except Exception as e:
        logging.error(f"FAILED to save {filename}: {str(e)}")
        print(f"FAILED to save {filename}: {str(e)}")