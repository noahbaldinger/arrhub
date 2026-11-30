package app.arrhub;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Message;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

import androidx.browser.customtabs.CustomTabColorSchemeParams;
import androidx.browser.customtabs.CustomTabsIntent;
import androidx.core.content.FileProvider;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import android.util.Base64;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * arrhub for Android: a full-screen WebView around the arrhub web app, with its own cookie store
 * (no external browser involved). Sign-in with Authentik happens inside the app; links to other
 * sites (Sonarr, Jellyfin, ...) open in whatever app handles them.
 *
 * The page can open the native settings dialog by navigating to arrhub-app://settings
 * (the web app shows an "App settings" entry when it runs inside this app).
 *
 * Authentik sign-in runs in a browser tab (Custom Tab), because passkeys do not work inside a WebView.
 * The app sends a challenge along; arrhub answers with arrhub-app://login?code=..., and the app redeems the
 * code together with the secret behind the challenge, so an intercepted code is useless to anyone else.
 */
public class MainActivity extends Activity {

    private static final String PREFS = "arrhub";
    private static final String KEY_URL = "server_url";
    private static final String KEY_VERIFIER = "login_verifier";
    private static final String KEY_VERIFIER_AT = "login_started_at";
    private static final long LOGIN_WINDOW_MS = 10 * 60 * 1000;
    private static final String KEY_UPDATE_CHECKED = "update_checked_at";
    private static final String KEY_UPDATE_DISMISSED = "update_dismissed";
    private static final long UPDATE_EVERY_MS = 6 * 60 * 60 * 1000;
    private static final int MAX_APK_BYTES = 50 * 1024 * 1024;

    private boolean updateBusy = false;
    private File pendingInstall = null;  // downloaded update waiting for the "install unknown apps" permission

    private WebView web;
    private boolean showingError = false;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#101010"));
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#101010"));
        root.addView(web, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);
        applyInsets(root);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setSupportMultipleWindows(true);  // target=_blank links go through onCreateWindow -> external app
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        // "arrhubOpen"/"arrhubUpdate" tell the page this app handles arrhub-app://open and arrhub-app://update
        s.setUserAgentString(s.getUserAgentString() + " arrhubApp/" + BuildConfig.VERSION_NAME + " arrhubOpen/1 arrhubUpdate/1");

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, false);

        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());

        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::goBack);
        }

        if (handleLoginIntent(getIntent())) return;
        if (state != null) {
            web.restoreState(state);
        } else {
            loadHome();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleLoginIntent(intent);
    }

    // ------------------------------------------------------------ Authentik sign-in through a browser tab

    private static String b64url(byte[] bytes) {
        return Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }

    /** Called when the web page wants /auth/login: open it in a Custom Tab with a fresh PKCE-style challenge. */
    private void startBrowserLogin(Uri loginUri) {
        byte[] secret = new byte[32];
        new SecureRandom().nextBytes(secret);
        String verifier = b64url(secret);
        String challenge;
        try {
            challenge = b64url(MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.US_ASCII)));
        } catch (NoSuchAlgorithmException e) {
            Toast.makeText(this, "Sign-in is not available on this device", Toast.LENGTH_LONG).show();
            return;
        }
        prefs().edit().putString(KEY_VERIFIER, verifier).putLong(KEY_VERIFIER_AT, System.currentTimeMillis()).apply();
        // rebuild the URL from scratch: only "next" is taken from the page, so it cannot smuggle in its own app/ac values
        Uri.Builder b = Uri.parse(serverUrl() + "/auth/login").buildUpon();
        String next = loginUri.getQueryParameter("next");
        if (next != null && next.startsWith("/") && !next.startsWith("//")) b.appendQueryParameter("next", next);
        Uri url = b.appendQueryParameter("app", "1").appendQueryParameter("ac", challenge).build();
        try {
            new CustomTabsIntent.Builder()
                    .setDefaultColorSchemeParams(new CustomTabColorSchemeParams.Builder().setToolbarColor(Color.parseColor("#202020")).build())
                    .setShowTitle(true)
                    .build()
                    .launchUrl(this, url);
        } catch (ActivityNotFoundException e) {
            openExternally(url);
        }
    }

    /** arrhub-app://login?code=... coming back from the browser: redeem it inside the WebView (sets the session cookie). */
    private boolean handleLoginIntent(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"arrhub-app".equals(data.getScheme()) || !"login".equals(data.getHost())) return false;
        String code = data.getQueryParameter("code");
        String verifier = prefs().getString(KEY_VERIFIER, null);
        long startedAt = prefs().getLong(KEY_VERIFIER_AT, 0);
        intent.setData(null);
        // ignore junk or stale hand-backs without throwing away a sign-in that is still in progress
        boolean fresh = System.currentTimeMillis() - startedAt < LOGIN_WINDOW_MS;
        if (code == null || !code.matches("[A-Za-z0-9_-]{40,64}") || verifier == null || !fresh) {
            if (!fresh) prefs().edit().remove(KEY_VERIFIER).remove(KEY_VERIFIER_AT).apply();
            if (web.getUrl() == null) loadHome();
            return true;
        }
        prefs().edit().remove(KEY_VERIFIER).remove(KEY_VERIFIER_AT).apply();
        showingError = false;
        web.loadUrl(serverUrl() + "/auth/app?code=" + Uri.encode(code) + "&v=" + Uri.encode(verifier));
        return true;
    }

    // ------------------------------------------------------------ settings

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private String serverUrl() {
        String url = prefs().getString(KEY_URL, BuildConfig.DEFAULT_URL);
        return url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
    }

    /** Hosts that stay inside the app: arrhub itself and the sign-in server. */
    private Set<String> inAppHosts() {
        Set<String> hosts = new HashSet<>();
        String own = Uri.parse(serverUrl()).getHost();
        if (own != null) hosts.add(own);
        if (!BuildConfig.AUTH_HOST.isEmpty()) hosts.add(BuildConfig.AUTH_HOST);
        return hosts;
    }

    /** Open arrhub, or ask for its address first (builds without a default address start here). */
    private void loadHome() {
        if (serverUrl().isEmpty()) showSettings();
        else web.loadUrl(serverUrl());
    }

    private void showSettings() {
        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(serverUrl());
        input.setSelectAllOnFocus(true);
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        FrameLayout box = new FrameLayout(this);
        box.setPadding(pad, pad / 2, pad, 0);
        box.addView(input);
        new AlertDialog.Builder(this)
                .setTitle("arrhub address")
                .setMessage("Where the app opens arrhub, e.g. https://arr.example.com or http://192.168.1.10:8484 at home.")
                .setView(box)
                .setPositiveButton("Save", (d, w) -> {
                    Uri u = Uri.parse(input.getText().toString().trim());
                    if (u.getHost() == null || u.getHost().isEmpty() || !("https".equals(u.getScheme()) || "http".equals(u.getScheme()))) {
                        Toast.makeText(this, "Enter a full address starting with https:// or http://", Toast.LENGTH_LONG).show();
                        return;
                    }
                    // keep only scheme, host and port
                    String url = u.getScheme() + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
                    prefs().edit().putString(KEY_URL, url).apply();
                    showingError = false;
                    web.clearHistory();
                    loadHome();
                })
                .setNeutralButton("Reset", (d, w) -> {
                    prefs().edit().remove(KEY_URL).apply();
                    showingError = false;
                    loadHome();
                })
                .setNegativeButton("Cancel", null)
                .setCancelable(!serverUrl().isEmpty())
                .show();
    }

    // ------------------------------------------------------------ navigation

    private boolean handle(Uri uri) {
        String scheme = uri.getScheme() == null ? "" : uri.getScheme();
        if ("arrhub-app".equals(scheme)) {
            if ("settings".equals(uri.getHost())) showSettings();
            else if ("retry".equals(uri.getHost())) { showingError = false; loadHome(); }
            else if ("open".equals(uri.getHost())) openApp(uri.getQueryParameter("app"), uri.getQueryParameter("url"));
            else if ("update".equals(uri.getHost())) checkForUpdate(true);
            return true;
        }
        Uri server = Uri.parse(serverUrl());
        String own = server.getHost();
        // in-app pages must use https; plain http only for the server itself, and only if you set an http address
        boolean secure = "https".equals(scheme) || ("http".equals(scheme) && "http".equals(server.getScheme()) && own != null && own.equals(uri.getHost()));
        if (secure && inAppHosts().contains(uri.getHost())) {
            if ("/auth/login".equals(uri.getPath()) && own != null && own.equals(uri.getHost())) {
                startBrowserLogin(uri);  // passkeys need a real browser
                return true;
            }
            return false;  // stay in the app
        }
        openExternally(uri);
        return true;
    }

    /** Native apps per service, first installed one wins. They don't take web links, so they open at their start screen. */
    private static final String[] JELLYFIN_APPS = {"org.jellyfin.mobile", "dev.jdtech.jellyfin", "org.jellyfin.androidtv"};

    private void openApp(String app, String url) {
        String[] pkgs = "jellyfin".equals(app) ? JELLYFIN_APPS : null;
        if (pkgs != null) {
            for (String pkg : pkgs) {
                Intent launch = getPackageManager().getLaunchIntentForPackage(pkg);
                if (launch != null) {
                    try { startActivity(launch); return; } catch (ActivityNotFoundException ignored) { }
                }
            }
        }
        if (url != null) openExternally(Uri.parse(url));  // no app installed: the web page (only http/https/mailto/tel)
    }

    private void openExternally(Uri uri) {
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
        if (!(scheme.equals("https") || scheme.equals("http") || scheme.equals("mailto") || scheme.equals("tel"))) {
            Toast.makeText(this, "Blocked a link of type " + scheme + ":", Toast.LENGTH_SHORT).show();
            return;
        }
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, uri));
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "No app can open " + uri, Toast.LENGTH_LONG).show();
        }
    }

    private void goBack() {
        if (!showingError && web.canGoBack()) web.goBack();
        else finish();
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {  // Android 12 and older
        goBack();
    }

    private void showError(String detail) {
        showingError = true;
        String html = "<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<body style='margin:0;background:#101010;color:#fff;font-family:sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh'>"
                + "<div style='max-width:320px;padding:24px;text-align:center'>"
                + "<h2 style='font-weight:400'>Can't reach arrhub</h2>"
                + "<p style='color:#aaa'>" + escape(serverUrl()) + "<br><small>" + escape(detail) + "</small></p>"
                + "<p><a href='arrhub-app://retry' style='display:inline-block;padding:10px 22px;border-radius:999px;background:#00a4dc;color:#000;text-decoration:none'>Try again</a></p>"
                + "<p><a href='arrhub-app://settings' style='color:#00a4dc'>Change address</a></p></div>";
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    private static String escape(String s) {
        return s == null ? "" : s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return handle(request.getUrl());
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            if (url != null && url.startsWith("http")) showingError = false;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (url != null && url.startsWith(serverUrl() + "/")) checkForUpdate(false);
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) showError(String.valueOf(error.getDescription()));
        }
    }

    private class Chrome extends WebChromeClient {
        /** window.open / target=_blank: catch the URL in a throw-away WebView and hand it to handle(). */
        @Override
        public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
            WebView catcher = new WebView(MainActivity.this);
            catcher.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest request) {
                    Uri uri = request.getUrl();
                    if (!handle(uri)) web.loadUrl(uri.toString());  // in-app host opened in a "new window"
                    v.destroy();
                    return true;
                }
            });
            ((WebView.WebViewTransport) resultMsg.obj).setWebView(catcher);
            resultMsg.sendToTarget();
            return true;
        }
    }

    // ------------------------------------------------------------ updates served by arrhub itself
    // arrhub serves the latest release build at /api/app (version) and /api/app/arrhub.apk (behind the sign-in).
    // The app checks every 6 hours and on demand. Before installing, it checks that the APK is this app (same package
    // name and signing key), so the server can never get a different app installed through this path.

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    /** GET a URL on the arrhub server with the app's session cookie; at most maxBytes. */
    private byte[] fetch(String url, String cookie, int maxBytes) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(15000);
            c.setReadTimeout(60000);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("Cookie", cookie);
            c.setRequestProperty("User-Agent", "arrhubApp/" + BuildConfig.VERSION_NAME);
            int status = c.getResponseCode();
            if (status == 401) throw new IOException("sign in first");
            if (status != 200) throw new IOException("server answered " + status);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[65536];
            try (InputStream in = c.getInputStream()) {
                for (int n; (n = in.read(buf)) > 0; ) {
                    out.write(buf, 0, n);
                    if (out.size() > maxBytes) throw new IOException("download too large");
                }
            }
            return out.toByteArray();
        } finally {
            c.disconnect();
        }
    }

    private void checkForUpdate(boolean manual) {
        if (updateBusy) return;
        if (!manual && System.currentTimeMillis() - prefs().getLong(KEY_UPDATE_CHECKED, 0) < UPDATE_EVERY_MS) return;
        String base = serverUrl();
        String cookie = CookieManager.getInstance().getCookie(base);
        if (cookie == null || cookie.isEmpty()) {
            if (manual) toast("Sign in first");
            return;  // not signed in yet: try again on a later page load
        }
        updateBusy = true;
        if (manual) Toast.makeText(this, "Checking for updates…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            try {
                JSONObject info = new JSONObject(new String(fetch(base + "/api/app", cookie, 65536), StandardCharsets.UTF_8));
                runOnUiThread(() -> {
                    updateBusy = false;
                    prefs().edit().putLong(KEY_UPDATE_CHECKED, System.currentTimeMillis()).apply();
                    offerUpdate(info, manual);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    updateBusy = false;
                    if (manual) toast("Couldn't check for updates: " + e.getMessage());
                });
            }
        }, "update-check").start();
    }

    private void offerUpdate(JSONObject info, boolean manual) {
        long code = info.optLong("versionCode", 0);
        if (!info.optBoolean("available") || code <= BuildConfig.VERSION_CODE) {
            if (manual) toast("The app is up to date (" + BuildConfig.VERSION_NAME + ")");
            return;
        }
        if (!manual && prefs().getLong(KEY_UPDATE_DISMISSED, 0) == code) return;  // "Later" was tapped for this one
        String sha = info.optString("sha256", "");
        long size = info.optLong("size", 0);
        if (!sha.matches("[0-9a-f]{64}") || size <= 0 || size > MAX_APK_BYTES) {
            if (manual) toast("The server offers an invalid update");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Update available")
                .setMessage("Version " + info.optString("versionName") + " is ready (you have " + BuildConfig.VERSION_NAME + ", "
                        + String.format(java.util.Locale.ROOT, "%.1f MB", size / 1048576.0) + ").")
                .setPositiveButton("Install", (d, w) -> downloadUpdate(sha, (int) size))
                .setNegativeButton("Later", (d, w) -> prefs().edit().putLong(KEY_UPDATE_DISMISSED, code).apply())
                .show();
    }

    private void downloadUpdate(String sha, int size) {
        if (updateBusy) return;
        String base = serverUrl();
        String cookie = CookieManager.getInstance().getCookie(base);
        if (cookie == null) { toast("Sign in first"); return; }
        updateBusy = true;
        Toast.makeText(this, "Downloading update…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            try {
                byte[] apk = fetch(base + "/api/app/arrhub.apk", cookie, size);
                StringBuilder hex = new StringBuilder();
                for (byte b : MessageDigest.getInstance("SHA-256").digest(apk)) hex.append(String.format("%02x", b));
                if (!hex.toString().equals(sha)) throw new IOException("the download is damaged, try again");
                File dir = new File(getCacheDir(), "updates");
                if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("no space for the download");
                File file = new File(dir, "arrhub.apk");
                try (FileOutputStream out = new FileOutputStream(file)) {
                    out.write(apk);
                }
                // the SHA-256 comes from the same server, so it only proves the download is complete. Only hand
                // Android an APK that really is this app, signed with this app's key: otherwise a hacked server
                // (or someone on the LAN with an http:// address) could get a different app installed as an "update".
                if (!isOwnUpdate(file)) {
                    //noinspection ResultOfMethodCallIgnored
                    file.delete();
                    throw new IOException("the download is not an arrhub build signed with this app's key");
                }
                runOnUiThread(() -> { updateBusy = false; install(file); });
            } catch (Exception e) {
                runOnUiThread(() -> { updateBusy = false; toast("Update failed: " + e.getMessage()); });
            }
        }, "update-download").start();
    }

    /** True if the APK has this app's package name and exactly the signing certificates of the installed app. */
    @SuppressWarnings("deprecation")
    private boolean isOwnUpdate(File apk) {
        try {
            PackageManager pm = getPackageManager();
            int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
            PackageInfo archive = pm.getPackageArchiveInfo(apk.getPath(), flags);
            if (archive == null || !getPackageName().equals(archive.packageName)) return false;
            Set<Signature> theirs = signers(archive);
            return !theirs.isEmpty() && theirs.equals(signers(pm.getPackageInfo(getPackageName(), flags)));
        } catch (PackageManager.NameNotFoundException | RuntimeException e) {
            return false;
        }
    }

    @SuppressWarnings("deprecation")
    private static Set<Signature> signers(PackageInfo info) {
        Signature[] sigs = null;
        if (Build.VERSION.SDK_INT >= 28) {
            if (info.signingInfo != null) sigs = info.signingInfo.getApkContentsSigners();
        } else {
            sigs = info.signatures;
        }
        return sigs == null ? new HashSet<>() : new HashSet<>(Arrays.asList(sigs));
    }

    private void install(File file) {
        if (!getPackageManager().canRequestPackageInstalls()) {
            pendingInstall = file;  // continue in onResume once the permission is granted
            new AlertDialog.Builder(this)
                    .setTitle("Allow updates")
                    .setMessage("Android asks once: allow arrhub to install apps, so it can install its own updates.")
                    .setPositiveButton("Open settings", (d, w) -> {
                        try {
                            startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())));
                        } catch (ActivityNotFoundException e) {
                            toast("Allow \"Install unknown apps\" for arrhub in Android's settings");
                        }
                    })
                    .setNegativeButton("Cancel", (d, w) -> pendingInstall = null)
                    .show();
            return;
        }
        pendingInstall = null;
        Uri uri = FileProvider.getUriForFile(this, getPackageName() + ".updates", file);
        Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            startActivity(i);
        } catch (ActivityNotFoundException e) {
            toast("This phone has no package installer");
        }
    }

    // ------------------------------------------------------------ lifecycle

    /** Android 15 draws edge to edge: keep the page clear of the status and navigation bars. */
    private void applyInsets(View root) {
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int top, bottom, left, right;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
                top = i.top; bottom = i.bottom; left = i.left; right = i.right;
            } else {
                top = insets.getSystemWindowInsetTop(); bottom = insets.getSystemWindowInsetBottom();
                left = insets.getSystemWindowInsetLeft(); right = insets.getSystemWindowInsetRight();
            }
            v.setPadding(left, top, right, bottom);
            return insets;
        });
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();  // keep the sign-in across app restarts
        web.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        if (pendingInstall != null && getPackageManager().canRequestPackageInstalls()) install(pendingInstall);
    }

    @Override
    protected void onDestroy() {
        web.destroy();
        super.onDestroy();
    }
}
