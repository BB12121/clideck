package dev.clideck.mobile;

import android.Manifest;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;

import androidx.annotation.NonNull;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import androidx.core.content.ContextCompat;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.concurrent.TimeUnit;

public class CompletionMonitorWorker extends Worker {
    private static final String WORK_NAME = "clideck-completion-monitor";
    private static final String CHANNEL_ID = "clideck-task-completions-v2";
    private static final String CAPACITOR_PREFS = "CapacitorStorage";
    private static final String PROFILES_KEY = "clideck.profiles";
    private static final String ACTIVE_PROFILE_KEY = "clideck.activeProfileId";
    private static final String KNOWN_STATUSES_KEY = "clideck.backgroundKnownStatuses";
    private static final String NOTIFIED_KEYS = "clideck.backgroundNotifiedCompleted";
    private static final String COMPLETED_STATUS = "completed";

    public CompletionMonitorWorker(@NonNull Context context, @NonNull WorkerParameters workerParams) {
        super(context, workerParams);
    }

    public static void schedule(Context context) {
        Constraints constraints = new Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build();
        PeriodicWorkRequest request = new PeriodicWorkRequest.Builder(CompletionMonitorWorker.class, 15, TimeUnit.MINUTES)
            .setConstraints(constraints)
            .build();
        WorkManager.getInstance(context.getApplicationContext()).enqueueUniquePeriodicWork(
            WORK_NAME,
            ExistingPeriodicWorkPolicy.UPDATE,
            request
        );
    }

    @NonNull
    @Override
    public Result doWork() {
        try {
            monitorOnce(getApplicationContext());
            return Result.success();
        } catch (IOException error) {
            return Result.retry();
        } catch (JSONException error) {
            return Result.success();
        }
    }

    public static void monitorOnce(Context context) throws IOException, JSONException {
        SharedPreferences prefs = context.getSharedPreferences(CAPACITOR_PREFS, Context.MODE_PRIVATE);
        JSONObject profile = activeProfile(prefs);
        if (profile == null) {
            return;
        }
        JSONObject snapshot = requestSnapshot(profile);
        detectCompletedSessions(context, prefs, snapshot);
    }

    private static JSONObject activeProfile(SharedPreferences prefs) throws JSONException {
        String profilesValue = prefs.getString(PROFILES_KEY, null);
        String activeId = prefs.getString(ACTIVE_PROFILE_KEY, null);
        if (profilesValue == null || activeId == null) {
            return null;
        }
        JSONArray profiles = new JSONArray(profilesValue);
        for (int index = 0; index < profiles.length(); index++) {
            JSONObject profile = profiles.optJSONObject(index);
            if (profile != null && activeId.equals(profile.optString("id"))) {
                String host = profile.optString("host", "");
                int port = profile.optInt("port", 0);
                String token = profile.optString("token", "");
                if (isAllowedLanHttpHost(host) && port >= 1 && port <= 65535 && !token.trim().isEmpty()) {
                    return profile;
                }
            }
        }
        return null;
    }

    private static JSONObject requestSnapshot(JSONObject profile) throws IOException, JSONException {
        String host = profile.optString("host");
        int port = profile.optInt("port");
        String token = profile.optString("token");
        URL url = new URL("http://" + host + ":" + port + "/agent-console/api/snapshot?refresh=1");
        HttpURLConnection connection = (HttpURLConnection) url.openConnection();
        connection.setRequestMethod("GET");
        connection.setConnectTimeout(10_000);
        connection.setReadTimeout(15_000);
        connection.setRequestProperty("Accept", "application/json");
        connection.setRequestProperty("Authorization", "Bearer " + token);
        int status = connection.getResponseCode();
        InputStream stream = status >= 200 && status < 300 ? connection.getInputStream() : connection.getErrorStream();
        String body = readAll(stream);
        connection.disconnect();
        if (status < 200 || status >= 300) {
            throw new IOException("CliDeck snapshot failed with HTTP " + status);
        }
        return new JSONObject(body);
    }

    private static void detectCompletedSessions(Context context, SharedPreferences prefs, JSONObject snapshot) throws JSONException {
        JSONObject previousStatuses = readObject(prefs.getString(KNOWN_STATUSES_KEY, null));
        JSONObject notifiedKeys = readObject(prefs.getString(NOTIFIED_KEYS, null));
        JSONObject nextStatuses = new JSONObject();
        JSONArray hosts = snapshot.optJSONArray("hosts");
        if (hosts == null) {
            return;
        }

        for (int hostIndex = 0; hostIndex < hosts.length(); hostIndex++) {
            JSONObject host = hosts.optJSONObject(hostIndex);
            if (host == null) continue;
            JSONArray sessions = host.optJSONArray("sessions");
            if (sessions == null) continue;
            for (int sessionIndex = 0; sessionIndex < sessions.length(); sessionIndex++) {
                JSONObject session = sessions.optJSONObject(sessionIndex);
                if (session == null) continue;
                String key = session.optString("key", "");
                String status = session.optString("status", "");
                if (key.isEmpty()) continue;
                String previous = previousStatuses.optString(key, "");
                nextStatuses.put(key, status);
                if (!COMPLETED_STATUS.equals(status)) {
                    notifiedKeys.remove(key);
                }
                if (COMPLETED_STATUS.equals(status) && !COMPLETED_STATUS.equals(previous) && previousStatuses.has(key) && !notifiedKeys.optBoolean(key, false)) {
                    notifyCompleted(context, session, host);
                    notifiedKeys.put(key, true);
                }
            }
        }

        prefs.edit()
            .putString(KNOWN_STATUSES_KEY, nextStatuses.toString())
            .putString(NOTIFIED_KEYS, notifiedKeys.toString())
            .apply();
    }

    private static void notifyCompleted(Context context, JSONObject session, JSONObject host) {
        createNotificationChannel(context);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            return;
        }

        Intent intent = new Intent(context, MainActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pendingIntent = PendingIntent.getActivity(
            context,
            0,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );

        String title = "CliDeck task completed";
        String body = sessionTitle(session, host);
        Uri sound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        NotificationCompat.Builder builder = new NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_sys_upload_done)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(new NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setVibrate(new long[] { 0, 250, 160, 250 })
            .setSound(sound)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setAutoCancel(true)
            .setContentIntent(pendingIntent);

        NotificationManagerCompat.from(context).notify(Math.abs(session.optString("key", body).hashCode()), builder.build());
    }

    private static void createNotificationChannel(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        if (manager == null || manager.getNotificationChannel(CHANNEL_ID) != null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(CHANNEL_ID, "CliDeck task completions", NotificationManager.IMPORTANCE_HIGH);
        channel.setDescription("Alerts when a monitored CliDeck task completes.");
        channel.enableVibration(true);
        channel.setVibrationPattern(new long[] { 0, 250, 160, 250 });
        channel.setLockscreenVisibility(android.app.Notification.VISIBILITY_PUBLIC);
        Uri sound = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
        AudioAttributes attributes = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_NOTIFICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build();
        channel.setSound(sound, attributes);
        manager.createNotificationChannel(channel);
    }

    private static String sessionTitle(JSONObject session, JSONObject host) {
        String project = session.optString("project_name", "");
        if (!project.isEmpty()) return project;
        String cwd = session.optString("cwd", "");
        if (!cwd.isEmpty()) return cwd;
        String sessionId = session.optString("session_id", "");
        if (!sessionId.isEmpty()) return sessionId;
        String label = host.optString("host_label", "CliDeck");
        String platform = session.optString("platform", "session");
        return label + " / " + platform;
    }

    private static JSONObject readObject(String value) {
        if (value == null || value.trim().isEmpty()) {
            return new JSONObject();
        }
        try {
            return new JSONObject(value);
        } catch (JSONException error) {
            return new JSONObject();
        }
    }

    private static String readAll(InputStream stream) throws IOException {
        if (stream == null) {
            return "{}";
        }
        StringBuilder builder = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                builder.append(line);
            }
        }
        return builder.toString();
    }

    private static boolean isAllowedLanHttpHost(String host) {
        String value = host.trim().toLowerCase(Locale.ROOT);
        if (value.isEmpty()) return false;
        if ("localhost".equals(value) || "127.0.0.1".equals(value) || value.endsWith(".local")) return true;
        if (value.matches("^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")) return true;

        String[] parts = value.split("\\.");
        if (parts.length != 4) return false;
        int[] octets = new int[4];
        for (int index = 0; index < parts.length; index++) {
            try {
                octets[index] = Integer.parseInt(parts[index]);
            } catch (NumberFormatException error) {
                return false;
            }
            if (octets[index] < 0 || octets[index] > 255) return false;
        }
        return octets[0] == 10 ||
            (octets[0] == 100 && octets[1] >= 64 && octets[1] <= 127) ||
            (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31) ||
            (octets[0] == 192 && octets[1] == 168);
    }
}
