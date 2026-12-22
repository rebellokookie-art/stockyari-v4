package com.stockyari.v4;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assume.assumeNotNull;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.SystemClock;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.io.InputStream;
import java.util.Scanner;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import org.json.JSONObject;
import org.json.JSONTokener;
import org.junit.After;
import org.junit.FixMethodOrder;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.junit.runners.MethodSorters;

/**
 * Drives the installed app through its own screens. The tests run in name order and build on each other.
 * Those that need a server take its address from the runner arguments backendUrl and apiKey
 * (see .github/scripts/android-e2e.sh); without them they are skipped.
 */
@RunWith(AndroidJUnit4.class)
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
public class AppEndToEndTest {

    private static final String HELPERS =
        "window.tap = text => { const b = [...document.querySelectorAll('button')].find(b => b.offsetParent && !b.disabled"
            + " && b.innerText.toLowerCase().includes(text.toLowerCase()));"
            + " if (!b) return false; b.scrollIntoView({block: 'center'}); b.click(); return true; };"
            + "window.fill = (hint, value) => { const i = [...document.querySelectorAll('input')].find(i => i.placeholder.startsWith(hint));"
            + " if (!i) return false; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, value);"
            + " i.dispatchEvent(new Event('input', {bubbles: true})); return true; };"
            + "window.shows = text => document.body.innerText.toLowerCase().includes(text.toLowerCase());";

    private final Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
    private final String backendUrl = InstrumentationRegistry.getArguments().getString("backendUrl");
    private final String apiKey = InstrumentationRegistry.getArguments().getString("apiKey");
    private ActivityScenario<MainActivity> app;

    @After
    public void closeApp() {
        if (app != null) app.close();
    }

    private Object js(String expression) throws Exception {
        AtomicReference<String> result = new AtomicReference<>();
        CountDownLatch answered = new CountDownLatch(1);
        app.onActivity(activity -> activity.getBridge().getWebView().evaluateJavascript(expression, value -> {
            result.set(value);
            answered.countDown();
        }));
        assertTrue("The WebView did not answer: " + expression, answered.await(20, TimeUnit.SECONDS));
        return new JSONTokener(result.get()).nextValue();
    }

    private void waitUntil(String expression, int seconds) throws Exception {
        long deadline = SystemClock.elapsedRealtime() + seconds * 1000L;
        while (!Boolean.TRUE.equals(js("Boolean(" + expression + ")"))) {
            if (SystemClock.elapsedRealtime() > deadline) {
                throw new AssertionError("Timed out: " + expression + " | screen: " + js("document.body.innerText.slice(0, 700)"));
            }
            SystemClock.sleep(250);
        }
    }

    private void openApp() throws Exception {
        app = ActivityScenario.launch(MainActivity.class);
        waitUntil("document.querySelector('.brand')", 60);
        js(HELPERS + "true");
    }

    private void tap(String text) throws Exception {
        waitUntil("tap(" + JSONObject.quote(text) + ")", 30);
    }

    private void openTab(String name) throws Exception {
        tap(name);
        SystemClock.sleep(500);
    }

    @Test
    public void test1_installedAppIsTheV5Release() throws Exception {
        PackageInfo info = context.getPackageManager().getPackageInfo("com.stockyari.v4", 0);
        assertEquals("5.0.0", info.versionName);
        assertTrue("V4.6 shipped as version code 2", info.versionCode > 2);
        assertEquals("StockYari V5", context.getApplicationInfo().loadLabel(context.getPackageManager()).toString());
        try (InputStream page = context.getAssets().open("public/index.html")) {
            String html = new Scanner(page, "UTF-8").useDelimiter("\\A").next();
            String script = html.replaceAll("(?s).*src=\"/(assets/[^\"]+\\.js)\".*", "$1");
            context.getAssets().open("public/" + script).close(); // throws if the web bundle was not packaged
        }
    }

    @Test
    public void test2_firstStartShowsTheAppAndAsksForTheBackend() throws Exception {
        openApp();
        assertTrue(js("document.querySelector('.brand').innerText").toString().contains("V5.0.0"));
        waitUntil("shows('PAPER_ONLY') && shows('Backend Setup Required')", 20);
    }

    @Test
    public void test3_secretsAreEncryptedByTheKeystoreAndSurviveARestart() throws Exception {
        openApp();
        js("Capacitor.Plugins.SecureStorage.set({key: 'probe', value: 'gupt-चाबी-42'}).then(() => window.saved = true); true");
        waitUntil("window.saved", 20);
        String stored = context.getSharedPreferences("stockyari_secure_prefs", Context.MODE_PRIVATE).getString("probe", "");
        assertTrue("Nothing was stored", stored.contains(":"));
        assertFalse("Stored in plain text", stored.contains("gupt"));
        app.close();
        openApp();
        js("Capacitor.Plugins.SecureStorage.get({key: 'probe'}).then(r => window.read = r.value); true");
        waitUntil("window.read", 20);
        assertEquals("gupt-चाबी-42", js("window.read"));
        js("Capacitor.Plugins.SecureStorage.set({key: 'probe', value: ''}); true");
    }

    @Test
    public void test4_connectsShowsLivePricesTradesOnPaperAndPauses() throws Exception {
        assumeNotNull(backendUrl);
        openApp();
        openTab("Control");
        assertEquals(true, js("fill('HTTPS Backend URL', " + JSONObject.quote(backendUrl) + ")"));
        assertEquals(true, js("fill('X-Stockyari-API-Key', " + JSONObject.quote(apiKey) + ")"));
        tap("Test & Reconnect");
        waitUntil("shows('Backend connected · 5.0.0 · PAPER_ONLY')", 30);
        assertEquals("The key must only be in the Keystore", JSONObject.NULL, js("localStorage.getItem('stockyari_api_key')"));

        openTab("Watch");
        waitUntil("shows('₹24,600.00') && shows('LIVE')", 30);
        tap("Paper Intraday");
        waitUntil("shows('Paper Fill:')", 30);

        openTab("Portfolio");
        waitUntil("shows('Open Paper Positions (1)')", 30);
        tap("Set Capital"); // a PUT request, which the server's cross-origin rules used to refuse
        waitUntil("shows('Demo capital updated')", 30);

        openTab("Control");
        tap("Emergency Pause All");
        tap("Resume From Emergency Pause");
        waitUntil("shows('Emergency Pause All')", 30);
    }

    @Test
    public void test5_reconnectsByItselfAfterARestart() throws Exception {
        assumeNotNull(backendUrl);
        openApp();
        waitUntil("shows('₹24,600.00') && !shows('Backend Setup Required')", 40);
        openTab("Portfolio");
        waitUntil("shows('Open Paper Positions (1)')", 30);
    }
}
