/**
 * Adda247 fetch proxy for NEWS_and_CA_Updater.
 *
 * Deploy this file in the SEPARATE Adda247 proxy Apps Script project
 * (not the Google Drive upload bridge and not the email notification project).
 *
 * Required Script Property:
 *   PROXY_SECRET - must match GitHub Actions secret ADDA247_PROXY_SECRET.
 *
 * Deploy as Web App:
 *   Execute as: Me
 *   Who has access: Anyone
 *
 * The endpoint returns the origin HTTP status and HTML to the Python scraper.
 * It retries transient origin failures (including intermittent 403 responses)
 * before returning the final status. A proxy HTTP 200 must never disguise an
 * origin HTTP 403 as a successful fetch.
 */

const ADDA247_PROXY_SECRET_PROPERTY = 'PROXY_SECRET';
const ADDA247_ALLOWED_HOSTS = [
  'currentaffairs.adda247.com',
  'www.currentaffairs.adda247.com'
];
const ADDA247_DEFAULT_HEADERS = {
  'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
  'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
  'Accept-Language': 'en-US,en;q=0.9',
  'Cache-Control': 'no-cache',
  'Pragma': 'no-cache',
  'Referer': 'https://currentaffairs.adda247.com/'
};
const ADDA247_PAGE_URLS = {
  homepage: 'https://currentaffairs.adda247.com/',
  latest: 'https://currentaffairs.adda247.com/latest-posts/',
  banking: 'https://currentaffairs.adda247.com/banking-current-affairs/'
};

function doGet() {
  return jsonResponse({
    ok: true,
    service: 'Adda247 fetch proxy',
    method: 'POST'
  });
}

function doPost(e) {
  try {
    if (!e || !e.postData || !e.postData.contents) {
      return jsonResponse({ ok: false, error: 'Missing request body' });
    }

    const requestData = JSON.parse(e.postData.contents);
    const expectedSecret = PropertiesService.getScriptProperties()
      .getProperty(ADDA247_PROXY_SECRET_PROPERTY);

    if (!expectedSecret || !requestData.secret ||
        !constantTimeEquals(String(requestData.secret), String(expectedSecret))) {
      return jsonResponse({ ok: false, error: 'Unauthorized' });
    }

    let targetUrl = '';
    if (requestData.page) {
      targetUrl = ADDA247_PAGE_URLS[String(requestData.page).toLowerCase()] || '';
      if (!targetUrl) {
        return jsonResponse({ ok: false, error: 'Invalid page key' });
      }
    } else {
      targetUrl = String(requestData.url || '').trim();
    }

    if (!isAllowedAdda247Url(targetUrl)) {
      return jsonResponse({ ok: false, error: 'URL is not an allowed Adda247 HTTPS URL' });
    }

    const fetchResult = fetchAdda247WithRetry(targetUrl);
    return jsonResponse({
      ok: fetchResult.status === 200 && fetchResult.html.length > 0,
      status: fetchResult.status,
      page: requestData.page || '',
      url: targetUrl,
      contentType: fetchResult.contentType,
      htmlLength: fetchResult.html.length,
      attempts: fetchResult.attempts,
      html: fetchResult.html
    });
  } catch (err) {
    console.error('Adda247 proxy error: ' + (err && err.stack ? err.stack : err));
    return jsonResponse({
      ok: false,
      error: String(err && err.message ? err.message : err)
    });
  }
}

function fetchAdda247WithRetry(targetUrl) {
  const maxAttempts = 3;
  const retryableStatuses = [403, 408, 429, 500, 502, 503, 504];
  let lastStatus = 0;
  let lastHtml = '';
  let lastContentType = '';

  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const response = UrlFetchApp.fetch(targetUrl, {
        method: 'get',
        headers: ADDA247_DEFAULT_HEADERS,
        followRedirects: true,
        muteHttpExceptions: true,
        validateHttpsCertificates: true
      });

      lastStatus = response.getResponseCode();
      lastHtml = response.getContentText() || '';
      lastContentType = response.getHeaders()['Content-Type'] ||
        response.getHeaders()['content-type'] || '';

      console.log(
        '[Adda247 proxy] Attempt ' + attempt + '/' + maxAttempts +
        ' | origin HTTP ' + lastStatus +
        ' | HTML chars ' + lastHtml.length +
        ' | ' + targetUrl
      );

      if (lastStatus === 200 && lastHtml.length > 0) {
        return {
          status: lastStatus,
          html: lastHtml,
          contentType: lastContentType,
          attempts: attempt
        };
      }

      if (retryableStatuses.indexOf(lastStatus) === -1) {
        break;
      }
    } catch (err) {
      console.error(
        '[Adda247 proxy] Attempt ' + attempt + '/' + maxAttempts +
        ' threw: ' + String(err)
      );
      lastHtml = String(err && err.message ? err.message : err);
      lastStatus = 0;
    }

    if (attempt < maxAttempts) {
      Utilities.sleep(attempt * 2000);
    }
  }

  return {
    status: lastStatus,
    html: lastHtml,
    contentType: lastContentType,
    attempts: maxAttempts
  };
}

function testAdda247Fetch() {
  const testUrls = [
    ADDA247_PAGE_URLS.homepage,
    ADDA247_PAGE_URLS.latest,
    ADDA247_PAGE_URLS.banking
  ];

  testUrls.forEach(function(url) {
    const result = fetchAdda247WithRetry(url);
    console.log(
      'TEST | HTTP ' + result.status +
      ' | attempts ' + result.attempts +
      ' | HTML chars ' + result.html.length +
      ' | ' + url
    );
  });
}

function isAllowedAdda247Url(url) {
  // Apps Script has no URL class, so parse the host with a strict pattern.
  const match = /^https:\/\/([^\/?#:@\\]+)(?::443)?(?:[\/?#]|$)/i.exec(String(url || ''));
  return !!match && ADDA247_ALLOWED_HOSTS.indexOf(match[1].toLowerCase()) !== -1;
}

function constantTimeEquals(a, b) {
  if (a.length !== b.length) return false;
  let difference = 0;
  for (let i = 0; i < a.length; i++) {
    difference |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return difference === 0;
}

function jsonResponse(data) {
  return ContentService
    .createTextOutput(JSON.stringify(data))
    .setMimeType(ContentService.MimeType.JSON);
}
