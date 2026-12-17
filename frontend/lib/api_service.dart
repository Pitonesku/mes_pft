import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'utils/logger.dart';
import 'models.dart';
import 'shift_context.dart';
import 'http_client_wrapper.dart';

class ApiService {
  /// SharedPreferences key where the configured server base URL is stored.
  static const String _baseUrlPrefKey = 'server_base_url';

  /// Default fallback URL used when no URL has been saved yet.
  static const String _defaultBaseUrl = "http://10.10.0.202:8000/api";

  /// Android/desktop: absolute URL to the backend server.
  /// This is mutable so it can be updated at runtime via [reinitialize].
  static String baseUrl = _defaultBaseUrl;

  /// Web: relative path so the browser hits the same origin
  /// the Flutter web app is served from (the FastAPI server).
  static String get effectiveBaseUrl => kIsWeb ? '/api' : baseUrl;

  static final http.Client _httpClient = createLoggingHttpClient();

  /// In-memory bearer token obtained from a successful login.
  static String? authToken;

  static const String _authTokenPrefKey = 'auth_token';

  /// Load the cached bearer token (if any) on app startup.
  static Future<void> loadSavedAuthToken() async {
    final prefs = await SharedPreferences.getInstance();
    final token = prefs.getString(_authTokenPrefKey);
    authToken = (token != null && !_isTokenExpired(token)) ? token : null;
    if (authToken == null && token != null) {
      await prefs.remove(_authTokenPrefKey);
    }
  }

  /// True when a bearer token's embedded ``exp`` claim is already in the past.
  /// Malformed tokens are treated as valid and left for the server to reject.
  static bool _isTokenExpired(String token) {
    try {
      final parts = token.split('.');
      if (parts.length < 2) return true;
      final payloadB64 = parts[0];
      final padding = '=' * (-payloadB64.length % 4);
      final payload = jsonDecode(utf8.decode(base64Url.decode(payloadB64 + padding)))
          as Map<String, dynamic>;
      final exp = payload['exp'];
      if (exp is int) {
        return DateTime.now().millisecondsSinceEpoch ~/ 1000 >= exp;
      }
    } catch (_) {}
    return false;
  }

  /// Persist the bearer token after a successful login.
  static Future<void> _saveAuthToken(String token) async {
    authToken = token;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_authTokenPrefKey, token);
  }

  static const String _userPrefKey = 'auth_user';

  /// Persist the authenticated user so the session can be restored on reload.
  static Future<void> saveUser(User user) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_userPrefKey, jsonEncode({
      'username': user.name,
      'email': user.email,
      'role_id': _roleIdFor(user.role),
      'is_inactive': user.isInactive,
    }));
  }

  /// Load the persisted user (or null when no session was saved).
  static Future<User?> loadSavedUser() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_userPrefKey);
      if (raw != null && raw.isNotEmpty) {
        return User.fromJson(jsonDecode(raw) as Map<String, dynamic>);
      }
    } catch (_) {}
    return null;
  }

  /// Wipe the stored session (token + user) — used by logout.
  static Future<void> clearSession() async {
    authToken = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_authTokenPrefKey);
    await prefs.remove(_userPrefKey);
  }

  static int _roleIdFor(UserRole role) => switch (role) {
        UserRole.superAdmin => 1,
        UserRole.manager => 2,
        UserRole.operator => 3,
      };

  /// Build the standard headers for authenticated JSON requests.
  static Map<String, String> _authHeaders() => {
    'Content-Type': 'application/json',
    if (authToken != null && authToken!.isNotEmpty)
      'Authorization': 'Bearer $authToken',
  };

  /// Load the saved server URL from SharedPreferences on app startup.
  /// Falls back to [_defaultBaseUrl] if nothing has been saved yet.
  static Future<void> loadSavedBaseUrl() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString(_baseUrlPrefKey);
    if (saved != null && saved.isNotEmpty) {
      baseUrl = saved;
      AppLog.i("🌐 Loaded saved server URL: $baseUrl");
    } else {
      AppLog.i("🌐 No saved server URL found. Using default: $baseUrl");
    }
  }

  /// Update the base URL at runtime and persist it to SharedPreferences.
  static Future<void> reinitialize(String newBaseUrl) async {
    baseUrl = newBaseUrl;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_baseUrlPrefKey, newBaseUrl);
    AppLog.i("🔧 ApiService re-initialized with new URL: $baseUrl");
  }

  /// Returns true if a server URL has already been saved in SharedPreferences.
  static Future<bool> isServerConfigured() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString(_baseUrlPrefKey);
    return saved != null && saved.isNotEmpty;
  }

  // --- REPORT SUBMISSION ---
  /// Submit a production report. Returns the server-side report id on success
  /// (also when the server reports a duplicate, in which case the existing id is
  /// returned so the caller can still link the PDF), or null on failure/offline.
  /// Plausibility warnings for a report before it is sent
  /// (POST /reports/check). Returns null when the server cannot be reached.
  static Future<List<String>?> checkReport(Map<String, dynamic> reportData) async {
    try {
      final response = await _httpClient
          .post(
            Uri.parse('$effectiveBaseUrl/reports/check'),
            headers: _authHeaders(),
            body: jsonEncode(reportData),
          )
          .timeout(const Duration(seconds: 4));
      if (response.statusCode != 200) return null;
      final body = jsonDecode(response.body);
      final checks = (body is Map ? body['checks'] : null) as List?;
      return [
        for (final c in checks ?? const [])
          if (c is Map && c['message'] != null) c['message'].toString(),
      ];
    } catch (_) {
      return null;
    }
  }

  /// Re-runs the plausibility checks on a saved report's current values
  /// (before Approve). Null when the server cannot be reached.
  static Future<List<String>?> getReportChecks(int reportId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/reports/$reportId/checks'), headers: _authHeaders())
          .timeout(const Duration(seconds: 6));
      if (response.statusCode != 200) return null;
      final body = jsonDecode(response.body);
      return [
        for (final c in (body is Map ? body['checks'] as List? : null) ?? const [])
          if (c is Map && c['message'] != null) c['message'].toString(),
      ];
    } catch (_) {
      return null;
    }
  }

  static Future<int?> submitProductionReport(
    Map<String, dynamic> reportData,
  ) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/reports'),
        headers: _authHeaders(),
        body: jsonEncode(reportData),
      );

      if (response.statusCode == 200 || response.statusCode == 201) {
        int? reportId;
        try {
          final body = jsonDecode(response.body);
          if (body is Map && body['report_id'] is int) {
            reportId = body['report_id'] as int;
          }
          if (body is Map && body['status'] == 'duplicate') {
            AppLog.w(
                "Report already exists on server (duplicate client_report_id, id=$reportId) — reusing existing id.");
          }
        } catch (_) {
          // Non-JSON body: no report id available to link the PDF to.
        }
        AppLog.i("Report successfully sent to server! (id=$reportId)");
        return reportId;
      } else {
        AppLog.e(
          "Server error sending report: ${response.statusCode} - ${response.body}",
        );
        return null;
      }
    } catch (e) {
      AppLog.w("No connection to server (offline). Report not sent.");
      return null;
    }
  }

  // --- VERSION INFO (web console) ---

  /// Full version payload: `version` (counts-based, legacy), `app_version`
  /// (backend software version) and `data_version`.
  static Future<Map<String, dynamic>?> fetchVersionInfo() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/version'))
          .timeout(const Duration(seconds: 5));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
    } catch (e) {
      AppLog.e("fetchVersionInfo error: $e");
    }
    return null;
  }

  /// Latest published APK version (`version_name`, `build_number`, ...).
  static Future<Map<String, dynamic>?> fetchLatestAppVersion() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/app/latest-version'))
          .timeout(const Duration(seconds: 5));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
    } catch (e) {
      AppLog.e("fetchLatestAppVersion error: $e");
    }
    return null;
  }

  /// Build number of the WEB bundle currently served by this server
  /// (`version.json` generated by `flutter build web`, same origin as the
  /// web console). Non-web platforms have no served web bundle -> null.
  static Future<Map<String, dynamic>?> fetchServedWebVersion() async {
    if (!kIsWeb) return null;
    try {
      final response = await _httpClient
          .get(Uri.parse('/version.json'))
          .timeout(const Duration(seconds: 5));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
    } catch (e) {
      AppLog.e("fetchServedWebVersion error: $e");
    }
    return null;
  }

  // --- CONNECTIVITY (offline login / server config) ---

  /// Quick reachability probe against the CURRENT base URL.
  static Future<bool> isServerReachable() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/version'))
          .timeout(const Duration(seconds: 3));
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Reachability probe against an arbitrary base URL (server setup screen).
  static Future<bool> testConnectionUrl(String baseUrl) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$baseUrl/version'))
          .timeout(const Duration(seconds: 3));
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  // --- VERSION SYNC ---
  static Future<String?> fetchServerVersion() async {
    try {
      AppLog.i("🔄 Checking server version at $effectiveBaseUrl/version");
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/version'))
          .timeout(const Duration(seconds: 3));
      if (response.statusCode == 200) {
        return jsonDecode(response.body)['version'];
      }
    } catch (e) {
      return null;
    }
    return null;
  }

  // --- AUTHENTICATION & LOGIN ---
  static Future<Map<String, dynamic>?> login(
    String username,
    String password,
  ) async {
    try {
      AppLog.i("🔐 Attempting login for user: $username at $effectiveBaseUrl/auth/login");
      final response = await _httpClient
          .post(
            Uri.parse('$effectiveBaseUrl/auth/login'),
            headers: _authHeaders(),
            body: jsonEncode({'username': username, 'password': password}),
          )
          .timeout(const Duration(seconds: 5));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body) as Map<String, dynamic>;
        final token = data['access_token'];
        if (token is String && token.isNotEmpty) {
          await _saveAuthToken(token);
        }
        _unauthorizedNotified = false; // allow the next expired session to redirect again
        AppLog.i("✅ Login successful for $username");
        return data;
      } else {
        AppLog.e("❌ Login failed: ${response.statusCode} - ${response.body}");
        return null;
      }
    } catch (e) {
      AppLog.e("❌ Login error", error: e);
      return null;
    }
  }

  // --- USERS SYNC ---
  static Future<List<dynamic>?> fetchUsersSync() async {
    try {
      AppLog.i("👥 Fetching users for sync from $effectiveBaseUrl/users-sync");
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/users-sync'), headers: _authHeaders())
          .timeout(const Duration(seconds: 5));
      if (response.statusCode == 200) {
        final users = jsonDecode(response.body) as List<dynamic>;
        AppLog.i("✅ Fetched ${users.length} users");
        return users;
      }
      AppLog.w("⚠️ Failed to fetch users: ${response.statusCode}");
      return null;
    } catch (e) {
      AppLog.e("❌ Error fetching users", error: e);
      return null;
    }
  }

  // --- DATA RETRIEVAL (GET) ---

  static Future<Map<String, dynamic>?> getPoAudit(int poId) async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/stats/po-audit/$poId'),
      );
      if (response.statusCode == 200) {
        // Return parsed JSON (Map)
        return jsonDecode(response.body);
      }
      return null;
    } catch (e) {
      AppLog.e("Error fetching PO audit: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchMachines() async {
    try {
      final response = await _httpClient.get(Uri.parse('$effectiveBaseUrl/machines'));
      if (response.statusCode == 200) return jsonDecode(response.body);
      return null;
    } catch (e) {
      AppLog.e("Error fetching machines: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchPurchaseOrders() async {
    try {
      final response = await _httpClient.get(Uri.parse('$effectiveBaseUrl/purchase-orders'));
      if (response.statusCode == 200) return jsonDecode(response.body);
      return null;
    } catch (e) {
      AppLog.e("Error fetching purchase orders: $e");
      return null;
    }
  }

  /// Fetch the most recent report for a given machine from the server.
  /// Used by the "copy from previous report" feature to work across all devices.
  /// Uses a query parameter to safely handle machine names with special chars (#, /, spaces).
  static Future<Map<String, dynamic>?> fetchLastReportByMachine(String machineName) async {
    try {
      final uri = Uri.parse('$effectiveBaseUrl/reports/last-by-machine')
          .replace(queryParameters: {'machine_name': machineName});
      final response = await _httpClient
          .get(uri)
          .timeout(const Duration(seconds: 5));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.w("Could not fetch last report for machine $machineName: $e");
      return null;
    }
  }

  /// Fetch a single production report by id (full detail with material lists).
  static Future<Map<String, dynamic>?> fetchReport(int id) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/reports/$id'), headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("Error fetching report $id: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchReports({
    required DateTime startDate,
    required DateTime endDate,
  }) async {
    try {
      final start = startDate.toIso8601String().split('T').first;
      final end = endDate.toIso8601String().split('T').first;
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/reports?start_date=$start&end_date=$end'),
      );
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("Error fetching reports: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchMaterials() async {
    try {
      final response = await _httpClient.get(Uri.parse('$effectiveBaseUrl/materials'));
      if (response.statusCode == 200) return jsonDecode(response.body);
      return null;
    } catch (e) {
      AppLog.e("Error fetching materials: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchUsers() async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/users'),
        headers: _authHeaders(),
      );
      if (response.statusCode == 200) return jsonDecode(response.body);
      return null;
    } catch (e) {
      AppLog.e("Error fetching users: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchShifts() async {
    try {
      final response = await _httpClient.get(Uri.parse('$effectiveBaseUrl/shifts'));
      if (response.statusCode == 200) return jsonDecode(response.body);
      return null;
    } catch (e) {
      AppLog.e("Error fetching shifts: $e");
      return null;
    }
  }

  // --- ОТПРАВКА ДАННЫХ НА СЕРВЕР (POST/CREATE) ---

  // 1. Добавить станок
  static Future<bool> addMachine(Machine machine) async {
    try {
      final response = await http.post(
        Uri.parse('$effectiveBaseUrl/machines'),
        headers: _authHeaders(),
        body: jsonEncode(machine.toJson()),
      );
      return response.statusCode == 200 || response.statusCode == 201;
    } catch (e) {
      AppLog.e("Error adding machine: $e");
      return false;
    }
  }

  static Future<bool> updateMachine(String oldName, Machine machine) async {
    try {
      final response = await http.put(
        Uri.parse('$effectiveBaseUrl/machines/${Uri.encodeComponent(oldName)}'),
        headers: _authHeaders(),
        body: jsonEncode(machine.toJson()),
      );
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("Error updating machine: $e");
      return false;
    }
  }

  static Future<bool> deleteMachine(String name) async {
    try {
      final response = await http.delete(
        Uri.parse('$effectiveBaseUrl/machines/${Uri.encodeComponent(name)}'),
      );
      return response.statusCode == 200 || response.statusCode == 204;
    } catch (e) {
      AppLog.e("Error deleting machine: $e");
      return false;
    }
  }

  // --- ЗАКАЗЫ (PO) ---

  static Future<PurchaseOrder?> addPurchaseOrder(PurchaseOrder po) async {
    try {
      final response = await http.post(
        Uri.parse('$effectiveBaseUrl/purchase-orders'),
        headers: _authHeaders(),
        body: jsonEncode(po.toJson()),
      );

      // If server created the PO successfully
      if (response.statusCode == 200 || response.statusCode == 201) {
        // Read server response (our PO with new ID)
        final Map<String, dynamic> responseData = jsonDecode(response.body);
        // Convert JSON back into Dart object and return it
        return PurchaseOrder.fromJson(responseData);
      } else {
        return null; // Server returned an error
      }
    } catch (e) {
      return null; // Network error (no internet, etc.)
    }
  }

  static Future<bool> updatePurchaseOrder(int id, PurchaseOrder po) async {
    try {
      final response = await http.put(
        Uri.parse('$effectiveBaseUrl/purchase-orders/$id'),
        headers: _authHeaders(),
        body: jsonEncode(po.toJson()),
      );
      return response.statusCode == 200;
    } catch (e) {
      return false;
    }
  }

  static Future<bool> deletePurchaseOrder(int id) async {
    try {
      final response = await http.delete(
        Uri.parse('$effectiveBaseUrl/purchase-orders/$id'),
        headers: _authHeaders(),
      );
      return response.statusCode == 200 || response.statusCode == 204;
    } catch (e) {
      return false;
    }
  }

  // 3. Добавить Материал
  static Future<bool> addMaterial(RawMaterial material) async {
    try {
      final body = jsonEncode(material.toJson());
      // print("SENDING: $body"); // Check payload

      final response = await http.post(
        Uri.parse('$effectiveBaseUrl/materials'),
        headers: _authHeaders(),
        body: body,
      );

      if (response.statusCode == 422) {
        // This will show the validation error in the IDE/console
        AppLog.e("SERVER VALIDATION ERROR: ${response.body}");
      }

      return response.statusCode == 200 || response.statusCode == 201;
    } catch (e) {
      AppLog.e("NETWORK ERROR: $e");
      return false;
    }
  }

  // ---- Edit Material ----
  static Future<bool> updateMaterial(
    String oldName,
    RawMaterial material,
  ) async {
    try {
      final response = await http.put(
        Uri.parse('$effectiveBaseUrl/materials/${Uri.encodeComponent(oldName)}'),
        headers: _authHeaders(),
        body: jsonEncode(material.toJson()),
      );
      return response.statusCode == 200;
    } catch (e) {
      return false;
    }
  }

  // --- УДАЛЕНИЕ МАТЕРИАЛА ---
  static Future<bool> deleteMaterial(String typeName) async {
    try {
      // Encode the name to handle special characters like / , . etc.
      final encoded = Uri.encodeComponent(typeName);
      final response = await http.delete(
        Uri.parse('$effectiveBaseUrl/materials/$encoded'),
      );
      return response.statusCode == 200 || response.statusCode == 204;
    } catch (e) {
      AppLog.e("Error deleting material: $e");
      return false;
    }
  }

  // 4. Добавить Пользователя
  static Future<bool> addUser(User user) async {
    try {
      final jsonBody = user.toJson();
      AppLog.d("📤 Sending user data: $jsonBody");

      final response = await http.post(
        Uri.parse('$effectiveBaseUrl/users'),
        headers: _authHeaders(),
        body: jsonEncode(jsonBody),
      );

      if (response.statusCode == 200 || response.statusCode == 201) {
        AppLog.i("✅ User created successfully");
        return true;
      } else if (response.statusCode == 422) {
        AppLog.e("❌ Validation error (422): ${response.body}");
        return false;
      } else {
        AppLog.e("❌ Server error (${response.statusCode}): ${response.body}");
        return false;
      }
    } catch (e) {
      AppLog.e("❌ Error adding user", error: e);
      return false;
    }
  }

  // 5. Update User
  static Future<bool> updateUser(User user) async {
    if (user.id == null) {
      AppLog.w("updateUser called without user id. Cannot update.");
      return false;
    }

    try {
      final jsonBody = user.toUpdateJson();
      AppLog.d("🔧 Updating user ${user.id}: $jsonBody");

      final response = await http.put(
        Uri.parse('$effectiveBaseUrl/users/${user.id}'),
        headers: _authHeaders(),
        body: jsonEncode(jsonBody),
      );

      if (response.statusCode == 200) {
        AppLog.i("✅ User updated successfully");
        return true;
      } else {
        AppLog.e(
          "❌ User update failed (${response.statusCode}): ${response.body}",
        );
        return false;
      }
    } catch (e) {
      AppLog.e("❌ Error updating user", error: e);
      return false;
    }
  }

  // 5. Add Shift
  static Future<bool> addShift(Shift shift) async {
    try {
      final response = await http.post(
        Uri.parse('$effectiveBaseUrl/shifts'),
        headers: _authHeaders(),
        body: jsonEncode(shift.toJson()),
      );
      return response.statusCode == 200 || response.statusCode == 201;
    } catch (e) {
      AppLog.e("Error adding shift: $e");
      return false;
    }
  }

  static Future<bool> updateShift(String oldName, Shift shift) async {
    try {
      final response = await http.put(
        Uri.parse('$effectiveBaseUrl/shifts/${Uri.encodeComponent(oldName)}'),
        headers: _authHeaders(),
        body: jsonEncode(shift.toJson()),
      );
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("Error updating shift: $e");
      return false;
    }
  }

  static Future<bool> deleteShift(String name) async {
    try {
      final response = await http.delete(
        Uri.parse('$effectiveBaseUrl/shifts/${Uri.encodeComponent(name)}'),
      );
      return response.statusCode == 200 || response.statusCode == 204;
    } catch (e) {
      AppLog.e("Error deleting shift: $e");
      return false;
    }
  }

  /// Toggle archive status for a production report.
  static Future<bool> archiveReport(int reportId, bool isArchived) async {
    try {
      final response = await _httpClient.put(
        Uri.parse('$effectiveBaseUrl/reports/$reportId'),
        headers: _authHeaders(),
        body: jsonEncode({'is_archived': isArchived}),
      );
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("Error archiving report: $e");
      return false;
    }
  }

  /// Verify (approve/reject) operator-entered report data (human-in-the-loop).
  /// [action] is "approve" or "reject". Returns the response body on success,
  /// or null on failure. On approve, `order_finalized` is true when this
  /// approval completed the order (cumulative rods reached the target).
  static Future<Map<String, dynamic>?> verifyReport(int reportId, String action) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/reports/$reportId/verify'),
        headers: _authHeaders(),
        body: jsonEncode({'action': action}),
      );
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("Error verifying report: $e");
      return null;
    }
  }

  /// Edit a production report (supervisor correction). Returns true on success.
  /// The backend marks the report "edited" and forces re-verification.
  static Future<bool> updateReport(int reportId, Map<String, dynamic> payload) async {
    try {
      final response = await _httpClient.put(
        Uri.parse('$effectiveBaseUrl/reports/$reportId'),
        headers: _authHeaders(),
        body: jsonEncode(payload),
      );
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("Error updating report: $e");
      return false;
    }
  }

  /// Fetch the per-field edit history (ReportEditLog) for a report.
  /// Returns {"report_id": int, "edits": [...]} or null.
  static Future<Map<String, dynamic>?> fetchReportEdits(int reportId) async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/reports/$reportId/edits'),
        headers: _authHeaders(),
      );
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("Error fetching report edits: $e");
      return null;
    }
  }

  /// Fetch the high-level audit log (ReportAuditLog) for a report.
  /// Returns {"report_id": int, "logs": [...]} or null.
  static Future<Map<String, dynamic>?> fetchReportLogs(int reportId) async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/reports/$reportId/logs'),
        headers: _authHeaders(),
      );
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("Error fetching report audit logs: $e");
      return null;
    }
  }

  /// Revert a report to its original (pre-edit) values. Returns true on success.
  static Future<bool> revertReport(int reportId) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/reports/$reportId/revert'),
        headers: _authHeaders(),
      );
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("Error reverting report: $e");
      return false;
    }
  }

  /// Sync a report with optional PDF data in a single call.
  /// Used when re-submitting locally-stored pending reports after network is restored.
  static Future<Map<String, dynamic>?> syncReport({
    required Map<String, dynamic> reportData,
    String? pdfBase64,
    String? pdfFilename,
  }) async {
    try {
      final payload = Map<String, dynamic>.from(reportData);
      if (pdfBase64 != null && pdfBase64.isNotEmpty) {
        payload['pdf_base64'] = pdfBase64;
        payload['pdf_filename'] = pdfFilename ?? 'report.pdf';
      }
      final response = await _httpClient
          .post(
            Uri.parse('$effectiveBaseUrl/reports/sync'),
            headers: _authHeaders(),
            body: jsonEncode(payload),
          )
          .timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        AppLog.i("Report synced to server (report+PDF)");
        return jsonDecode(response.body) as Map<String, dynamic>;
      } else {
        AppLog.e("Sync failed: ${response.statusCode} - ${response.body}");
        return null;
      }
    } catch (e) {
      AppLog.e("Sync error", error: e);
      return null;
    }
  }

  /// Upload a pre-generated PDF (as base64) to the server.
  /// Server saves it to LOCAL_PDF_ARCHIVE_PATH and uploads to Google Drive.
  static Future<Map<String, dynamic>> uploadPdf({
    required List<int> pdfBytes,
    required String filename,
    required String reportDate,
    int? reportId,
  }) async {
    try {
      final base64Pdf = base64Encode(pdfBytes);
      final response = await http.post(
        Uri.parse('$effectiveBaseUrl/reports/upload-pdf'),
        headers: _authHeaders(),
        body: jsonEncode({
          'pdf_base64': base64Pdf,
          'filename': filename,
          'report_date': reportDate,
          'report_id': ?reportId,
        }),
      ).timeout(const Duration(seconds: 60));

      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      } else {
        return {'status': 'error', 'error': 'Server returned ${response.statusCode}'};
      }
    } catch (e) {
      AppLog.e("Error uploading PDF: $e");
      return {'status': 'error', 'error': e.toString()};
    }
  }

  // --- AI ANALYSIS ---

  /// Build the authenticated header map for admin requests.
  ///
  /// The server now authenticates via the bearer token obtained at login, so
  /// the legacy X-User-Id header is no longer used.
  static Map<String, String> _adminHeaders(int userId) => _authHeaders();

  /// Send a natural-language question to the AI analysis endpoint.
  ///
  /// [userId]      — ID of the logged-in admin user (kept for compatibility; the
  ///                 bearer token is now used for authentication).
  /// [question]    — The question about production data.
  /// [sessionId]   — Optional session identifier for multi-turn conversation.
  /// [contextDays] — How many days of DB history to include as context (default 30).
  ///
  /// Returns the response map with keys: id, question, answer, session_id, created_at.
  /// Returns null on network error; throws [HttpException] on auth errors.
  static Future<Map<String, dynamic>?> analyzeWithAI({
    required int userId,
    required String question,
    String? sessionId,
    int contextDays = 30,
    String source = 'mobile',
  }) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/ai/analyze'),
        headers: _adminHeaders(userId),
        body: jsonEncode({
          'question': question,
          'session_id': ?sessionId,
          'context_days': contextDays,
          'source': source,
        }),
      ).timeout(const Duration(seconds: 90));

      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      } else if (response.statusCode == 403 || response.statusCode == 401) {
        AppLog.e("AI analyze: access denied (${response.statusCode})");
        return {'error': 'Access denied', 'status': response.statusCode};
      } else {
        AppLog.e("AI analyze error ${response.statusCode}: ${response.body}");
        return {'error': 'Server error ${response.statusCode}'};
      }
    } catch (e) {
      AppLog.e("AI analyze network error: $e");
      return null;
    }
  }

  /// Fetch AI analysis history (admin only).
  ///
  /// Returns a list of past Q&A entries, newest first.
  static Future<List<dynamic>?> fetchAIHistory({
    required int userId,
    int limit = 50,
    String? sessionId,
  }) async {
    try {
      final uri = Uri.parse('$effectiveBaseUrl/ai/history').replace(
        queryParameters: {
          'limit': '$limit',
          'session_id': ?sessionId,
        },
      );
      final response = await _httpClient
          .get(uri, headers: _adminHeaders(userId))
          .timeout(const Duration(seconds: 15));

      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      AppLog.w("fetchAIHistory: ${response.statusCode}");
      return null;
    } catch (e) {
      AppLog.e("fetchAIHistory error: $e");
      return null;
    }
  }

  // --- QUALITY (v2) ---

  /// Fetch the pre-computed internal quality summary for a production report.
  /// The server resolves report -> shift -> run; the frontend never computes stats.
  static Future<Map<String, dynamic>?> fetchReportQuality(int reportId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/reports/$reportId/quality'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchReportQuality error: $e");
      return null;
    }
  }

  /// Fetch raw rod-level measurements for a shift (JSON). Each rod carries a
  /// `rejected` boolean computed server-side (3x-tolerance outlier rule).
  static Future<Map<String, dynamic>?> fetchShiftMeasurements(int shiftId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId/measurements'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchShiftMeasurements error: $e");
      return null;
    }
  }

  /// Live quality telemetry for the shop-floor kiosk / TV display (no auth).
  static Future<Map<String, dynamic>?> fetchLiveQuality(
    String machine, {
    String windowType = 'rods',
    int windowValue = 50,
    String? since,
    String? until,
  }) async {
    try {
      final qp = <String, String>{'window_type': windowType, 'window_value': '$windowValue'};
      if (since != null) qp['since'] = since;
      if (until != null) qp['until'] = until;
      final uri = Uri.parse('$effectiveBaseUrl/v2/machines/${Uri.encodeComponent(machine)}/live-quality')
          .replace(queryParameters: qp);
      final response = await _httpClient.get(uri).timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchLiveQuality error: $e");
      return null;
    }
  }

  /// Quality Control module: filter options (machines, POs, shifts).
  static Future<Map<String, dynamic>?> fetchQualityFilters() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/quality/filters'))
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchQualityFilters error: $e");
      return null;
    }
  }

  /// Quality Control module: KPIs + specs + per-machine series + paginated rods.
  static Future<Map<String, dynamic>?> fetchQualityData({
    String? machine,
    int? poId,
    int? shiftId,
    int? reportId,
    String? date,
    String? shiftName,
    String window = 'rods',
    int windowValue = 50,
    int page = 1,
    int pageSize = 50,
    bool includeRaw = false,
    bool includeReport = false,
    String? fixedShift,
  }) async {
    try {
      final qp = <String, String>{
        'window': window,
        'window_value': '$windowValue',
        'page': '$page',
        'page_size': '$pageSize',
      };
      if (machine != null && machine != 'all') qp['machine'] = machine;
      if (poId != null) qp['po_id'] = '$poId';
      if (shiftId != null) qp['shift_id'] = '$shiftId';
      if (reportId != null) qp['report_id'] = '$reportId';
      if (date != null) qp['date'] = date;
      if (shiftName != null) qp['shift_name'] = shiftName;
      if (includeRaw) qp['include_raw'] = '1';
      if (includeReport) qp['include_report'] = '1';
      if (fixedShift != null) qp['fixed_shift'] = fixedShift;
      final uri = Uri.parse('$effectiveBaseUrl/v2/quality').replace(queryParameters: qp);
      final response = await _httpClient.get(uri).timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchQualityData error: $e");
      return null;
    }
  }

  /// URL for a shift's internal quality summary PDF.
  static String certificatePdfUrl(int shiftId) =>
      '$effectiveBaseUrl/v2/shifts/$shiftId/certificate.pdf';

  /// URL for the consolidated quality certificate of a whole order (all shifts).
  static String orderCertificatePdfUrl(int poId) =>
      '$effectiveBaseUrl/v2/pos/$poId/certificate.pdf';

  /// URL for a shift's measurements as CSV.
  static String measurementsCsvUrl(int shiftId) =>
      '$effectiveBaseUrl/v2/shifts/$shiftId/measurements?fmt=csv';

  /// Factory-wide quality defaults (tolerances & SD thresholds) for Settings.
  static Future<Map<String, dynamic>?> fetchQualitySettings() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/quality/settings'))
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchQualitySettings error: $e");
      return null;
    }
  }

  static Future<Map<String, dynamic>?> updateQualitySettings(Map<String, dynamic> payload) async {
    try {
      final response = await _httpClient
          .put(Uri.parse('$effectiveBaseUrl/v2/quality/settings'),
              headers: _authHeaders(), body: jsonEncode(payload))
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("updateQualitySettings error: $e");
      return null;
    }
  }

  /// Per-machine manual QC test config (visibility / required flags).
  static Future<Map<String, dynamic>?> fetchMachineManualTestConfig(int machineId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/machines/$machineId/manual-test-config'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchMachineManualTestConfig error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> updateMachineManualTestConfig(
      int machineId, Map<String, dynamic> config,
      {int? reminderIntervalMinutes,
      int? autoMeasurementAlarmMinutes,
      bool? autoMeasurementMismatchEnabled}) async {
    try {
      final body = <String, dynamic>{'config': config};
      if (reminderIntervalMinutes != null) {
        body['reminder_interval_minutes'] = reminderIntervalMinutes;
      }
      if (autoMeasurementAlarmMinutes != null) {
        body['auto_measurement_alarm_minutes'] = autoMeasurementAlarmMinutes;
      }
      if (autoMeasurementMismatchEnabled != null) {
        body['auto_measurement_mismatch_enabled'] = autoMeasurementMismatchEnabled;
      }
      final response = await _httpClient
          .put(Uri.parse('$effectiveBaseUrl/v2/machines/$machineId/manual-test-config'),
              headers: _authHeaders(), body: jsonEncode(body))
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("updateMachineManualTestConfig error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Auto-measurement heartbeat for the tablet alarm: last station measurement,
  /// the open order and the evaluated alarm status (ok | stale | mismatch |
  /// no_shift). Polled every 60s while a shift is open; failures are silent so
  /// a transient network blip can never log the operator out.
  static Future<Map<String, dynamic>?> fetchMeasurementHeartbeat(int machineId,
      {int windowMinutes = 30}) async {
    try {
      final response = await _httpClient
          .get(Uri.parse(
              '$effectiveBaseUrl/v2/machines/$machineId/measurement-heartbeat?window_minutes=$windowMinutes'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.w("fetchMeasurementHeartbeat error: $e");
      return null;
    }
  }

  /// Operator performance analytics (admin/supervisor/manager).
  /// [groupBy]: operator | machine | po | day | shift.
  static Future<Map<String, dynamic>?> fetchOperatorAnalytics({
    String? startDate,
    String? endDate,
    String groupBy = 'operator',
    int? operatorId,
    int? machineId,
    int? poId,
  }) async {
    try {
      final qp = <String, String>{'group_by': groupBy};
      if (startDate != null) qp['start_date'] = startDate;
      if (endDate != null) qp['end_date'] = endDate;
      if (operatorId != null) qp['operator_id'] = '$operatorId';
      if (machineId != null) qp['machine_id'] = '$machineId';
      if (poId != null) qp['po_id'] = '$poId';
      final uri = Uri.parse('$effectiveBaseUrl/v2/analytics/operators')
          .replace(queryParameters: qp);
      final response = await _httpClient
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOperatorAnalytics error: $e");
      return null;
    }
  }

  /// Drill-down for one operator: totals, per-run rows, per-MO roll-up, events.
  static Future<Map<String, dynamic>?> fetchOperatorDetail(int operatorId,
      {String? startDate, String? endDate}) async {
    try {
      final qp = <String, String>{};
      if (startDate != null) qp['start_date'] = startDate;
      if (endDate != null) qp['end_date'] = endDate;
      final uri = Uri.parse('$effectiveBaseUrl/v2/analytics/operators/$operatorId')
          .replace(queryParameters: qp);
      final response = await _httpClient
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOperatorDetail error: $e");
      return null;
    }
  }

  /// Manual QC checks + config for a machine's currently active run (dashboard).
  static Future<Map<String, dynamic>?> fetchMachineManualTests(int machineId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/machines/$machineId/manual-tests'))
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchMachineManualTests error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Odoo integration mode ('hybrid' | 'strict').
  static Future<String?> fetchOdooMode() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/settings/odoo'), headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body) as Map<String, dynamic>;
        return data['mode']?.toString();
      }
      return null;
    } catch (e) {
      AppLog.e("fetchOdooMode error: $e");
      return null;
    }
  }

  static Future<bool> updateOdooMode(String mode) async {
    try {
      final response = await _httpClient
          .put(Uri.parse('$effectiveBaseUrl/settings/odoo'),
              headers: _authHeaders(), body: jsonEncode({'mode': mode}))
          .timeout(const Duration(seconds: 15));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("updateOdooMode error: $e");
      return false;
    }
  }

  static Future<Map<String, dynamic>?> linkOdooOrder(int odooMoId, {int? localMoId}) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/odoo/link-order'),
        headers: _authHeaders(),
        body: jsonEncode({'odoo_mo_id': odooMoId, 'local_mo_id': localMoId}),
      ).timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("linkOdooOrder error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Mark an unlinked local order as not-for-Odoo (test/junk entries).
  static Future<bool> ignoreOdooOrder(int orderId) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/orders/$orderId/ignore-odoo'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) return true;
      _fail(response.statusCode, _detailFrom(response.body));
      return false;
    } catch (e) {
      AppLog.e("ignoreOdooOrder error: $e");
      _fail(null, e.toString());
      return false;
    }
  }

  /// Odoo MO chains for the manual link picker.
  static Future<List<dynamic>?> fetchOdooMos({String? q}) async {
    try {
      final uri = Uri.parse('$effectiveBaseUrl/v2/odoo/mos').replace(
        queryParameters: {
          if (q != null && q.isNotEmpty) 'q': q,
          'limit': '100',
        },
      );
      final response = await _httpClient
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 120));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooMos error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// On-demand Odoo MO sync by scope.
  static Future<Map<String, dynamic>?> syncOdooOrders({
    String scope = 'active',
    String? dateFrom,
    String? dateTo,
  }) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/odoo/sync-orders'),
        headers: _authHeaders(),
        body: jsonEncode({'scope': scope, 'date_from': dateFrom, 'date_to': dateTo}),
      ).timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("syncOdooOrders error: $e");
      return null;
    }
  }

  static Future<bool> dispatchOdooNow() async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/odoo/dispatch'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 60));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("dispatchOdooNow error: $e");
      return false;
    }
  }

  /// Status/detail of the last failed Odoo API call, so screens can show the
  /// server's message instead of a silent empty list or a wrong default state.
  static int? lastApiStatus;
  static String? lastApiDetail;

  /// Invoked when an authenticated request is rejected with 401 (missing,
  /// expired or otherwise invalid bearer token). Wired in main() to clear the
  /// session and send the user back to the login screen.
  static void Function()? onUnauthorized;

  /// One-shot guard so a burst of 401s (e.g. several protected calls firing on a
  /// stale screen) only redirects to login once. Reset after a successful login.
  static bool _unauthorizedNotified = false;

  static String _detailFrom(String body) {
    try {
      final d = jsonDecode(body);
      if (d is Map && d['detail'] != null) return d['detail'].toString();
    } catch (_) {}
    return body.length > 200 ? body.substring(0, 200) : body;
  }

  static void _fail(int? status, String detail) {
    lastApiStatus = status;
    lastApiDetail = detail;
    // Any 401 means the session is stale, expired or missing: clear the token and
    // redirect to login ONCE (the guard avoids a redirect loop from a burst of 401s).
    if (status == 401 && !_unauthorizedNotified) {
      _unauthorizedNotified = true;
      authToken = null;
      onUnauthorized?.call();
    }
  }

  /// Order Odoo sync state list for the Odoo Sync screen (superadmin).
  ///
  /// With [suggest] the backend returns `{orders: [...], suggest_error}` and every
  /// unlinked order carries `suggestions`; without it the plain list is returned.
  /// The result is always normalised to that map shape, so the order list renders
  /// even when the suggestion step failed (`suggest_error` explains why).
  static Future<Map<String, dynamic>?> fetchOdooOrdersSync({bool suggest = false}) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/odoo/orders-sync'
                  '${suggest ? '?suggest=true' : ''}'),
              headers: _authHeaders())
          .timeout(Duration(seconds: suggest ? 120 : 20));
      if (response.statusCode == 200) {
        final decoded = jsonDecode(response.body);
        if (decoded is List<dynamic>) {
          return {'orders': decoded, 'suggest_error': null};
        }
        return decoded as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooOrdersSync error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<bool> setOrderSyncMode(int orderId, String mode) async {
    try {
      final response = await _httpClient.put(
        Uri.parse('$effectiveBaseUrl/v2/orders/$orderId/sync-mode'),
        headers: _authHeaders(),
        body: jsonEncode({'sync_mode': mode}),
      ).timeout(const Duration(seconds: 15));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("setOrderSyncMode error: $e");
      return false;
    }
  }

  /// Finalize an order: computes cumulative production + consolidated quality,
  /// marks it completed, and pushes the Order Summary PDF to Odoo (root MO +
  /// latest backorder MO) for any linked order, regardless of sync_mode.
  static Future<Map<String, dynamic>?> closeOrder(int orderId) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/orders/$orderId/close'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("closeOrder error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Upload the Flutter-generated consolidated Order Summary PDF (base64).
  /// Stored on the order so finalization attaches THIS document to Odoo instead
  /// of the ReportLab fallback render.
  static Future<bool> uploadOrderSummaryPdf({
    required int orderId,
    required List<int> pdfBytes,
    required String filename,
  }) async {
    try {
      final base64Pdf = base64Encode(pdfBytes);
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/orders/$orderId/summary-pdf'),
        headers: _authHeaders(),
        body: jsonEncode({'pdf_base64': base64Pdf, 'filename': filename}),
      ).timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) return true;
      _fail(response.statusCode, _detailFrom(response.body));
      return false;
    } catch (e) {
      AppLog.e("uploadOrderSummaryPdf error: $e");
      return false;
    }
  }

  /// Material mapping overview; with [suggest] also asks Odoo for suggestions.
  static Future<Map<String, dynamic>?> fetchOdooMaterialMapping({bool suggest = false}) async {
    try {
      final uri = Uri.parse('$effectiveBaseUrl/v2/odoo/material-mapping'
          '${suggest ? '?suggest=true' : ''}');
      final response = await _httpClient
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooMaterialMapping error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> confirmOdooMaterialMapping({
    required int materialId,
    int? odooProductId,
    int? odooUomId,
    bool force = false,
  }) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/odoo/material-mapping'),
        headers: _authHeaders(),
        body: jsonEncode({
          'material_id': materialId,
          'odoo_product_id': odooProductId,
          'odoo_uom_id': odooUomId,
          'force': force,
        }),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("confirmOdooMaterialMapping error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Odoo shadow-mode log entries.
  static Future<Map<String, dynamic>?> fetchOdooShadowLog() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/odoo/shadow-log'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooShadowLog error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> requeueOdooShadow() async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/odoo/shadow/requeue'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("requeueOdooShadow error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> reconcileOdoo() async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/odoo/reconcile'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("reconcileOdoo error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> fetchOdooUnlinkedOrders() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/odoo/unlinked-orders'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 120));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooUnlinkedOrders error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> fetchOdooSyncSettings() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/odoo/sync-settings'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooSyncSettings error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<bool> setOdooSyncSettings(Map<String, dynamic> settings) async {
    try {
      final response = await _httpClient.put(
        Uri.parse('$effectiveBaseUrl/v2/odoo/sync-settings'),
        headers: _authHeaders(),
        body: jsonEncode(settings),
      ).timeout(const Duration(seconds: 15));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("setOdooSyncSettings error: $e");
      return false;
    }
  }

  /// Odoo product feed for the manual material-mapping picker.
  static Future<List<dynamic>?> fetchOdooProducts({String? category, String? q}) async {
    try {
      final uri = Uri.parse('$effectiveBaseUrl/v2/odoo/products').replace(
        queryParameters: {
          'category': ?category,
          if (q != null && q.isNotEmpty) 'q': q,
          'limit': '100',
        },
      );
      final response = await _httpClient
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchOdooProducts error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Runtime shadow-mode toggle (persisted in system_settings, no restart needed).
  static Future<bool> setOdooShadowMode(bool enabled) async {
    try {
      final response = await _httpClient.put(
        Uri.parse('$effectiveBaseUrl/v2/odoo/shadow-mode'),
        headers: _authHeaders(),
        body: jsonEncode({'enabled': enabled}),
      ).timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) return true;
      _fail(response.statusCode, _detailFrom(response.body));
      return false;
    } catch (e) {
      AppLog.e("setOdooShadowMode error: $e");
      _fail(null, e.toString());
      return false;
    }
  }

  // ---------------------------------------------------------------------------
  // Station profiles (Settings -> Quality Stations)
  // ---------------------------------------------------------------------------

  static Future<List<dynamic>?> fetchStationProfiles() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/station-profiles'), headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchStationProfiles error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> saveStationProfile(
      Map<String, dynamic> payload, {int? id}) async {
    try {
      final uri = Uri.parse(
          '$effectiveBaseUrl/v2/station-profiles${id == null ? '' : '/$id'}');
      final response = id == null
          ? await _httpClient
              .post(uri, headers: _authHeaders(), body: jsonEncode(payload))
              .timeout(const Duration(seconds: 20))
          : await _httpClient
              .put(uri, headers: _authHeaders(), body: jsonEncode(payload))
              .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("saveStationProfile error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<bool> deleteStationProfile(int id) async {
    try {
      final response = await _httpClient
          .delete(Uri.parse('$effectiveBaseUrl/v2/station-profiles/$id'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("deleteStationProfile error: $e");
      return false;
    }
  }

  static Future<Map<String, dynamic>?> generateStationKey(int profileId) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/station-profiles/$profileId/generate-key'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("generateStationKey error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<bool> revokeStationKey(int profileId) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/station-profiles/$profileId/revoke-key'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("revokeStationKey error: $e");
      return false;
    }
  }

  /// Download the ready-to-run agent bundle (ZIP) for a station profile.
  static Future<Uint8List?> downloadStationAgentBundle(int profileId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/station-profiles/$profileId/download-agent'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) {
        return response.bodyBytes;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("downloadStationAgentBundle error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  // ---------------------------------------------------------------------------
  // Shift lifecycle + manual in-process QC
  // ---------------------------------------------------------------------------

  static const _shiftCtxKey = 'active_shift_ctx';

  static Future<ShiftContext?> loadShiftContext() async {
    final prefs = await SharedPreferences.getInstance();
    return ShiftContext.fromString(prefs.getString(_shiftCtxKey));
  }

  static Future<void> saveShiftContext(ShiftContext ctx) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_shiftCtxKey, jsonEncode(ctx.toJson()));
  }

  static Future<void> clearShiftContext() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_shiftCtxKey);
  }

  static Future<Map<String, dynamic>?> startShift({
    required int machineId,
    String? moRef,
    int? poId,
    String? shiftName,
    DateTime? scheduledEndAt,
    bool takeover = false,
  }) async {
    try {
      final response = await _httpClient
          .post(
              Uri.parse('$effectiveBaseUrl/v2/shifts'),
              headers: _authHeaders(),
              body: jsonEncode({
                'machine_id': machineId,
                'mo_ref': ?moRef,
                'po_id': ?poId,
                'shift_name': ?shiftName,
                if (scheduledEndAt != null) 'scheduled_end_at': scheduledEndAt.toIso8601String(),
                if (takeover) 'takeover': true,
              }))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("startShift error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<bool> completeShift(int shiftId,
      {List<Map<String, dynamic>> materialLogs = const [],
      List<Map<String, dynamic>> scrapLogs = const []}) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId/close'),
              headers: _authHeaders(),
              body: jsonEncode({
                'material_logs': materialLogs,
                'scrap_logs': scrapLogs,
              }))
          .timeout(const Duration(seconds: 30));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("completeShift error: $e");
      return false;
    }
  }

  /// Soft-delete an empty AUTO_CLOSED/CLOSED shift (supervisor only). Returns true on
  /// success; false when it was refused (see [lastApiDetail]) or the call failed.
  static Future<bool> discardShift(int shiftId) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId/discard'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) return true;
      _fail(response.statusCode, _detailFrom(response.body));
      return false;
    } catch (e) {
      AppLog.e("discardShift error: $e");
      _fail(null, e.toString());
      return false;
    }
  }

  static Future<bool> stopShift(int shiftId) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId/stop'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 30));
      return response.statusCode == 200;
    } catch (e) {
      AppLog.e("stopShift error: $e");
      return false;
    }
  }

  static Future<Map<String, dynamic>?> switchMo(int shiftId,
      {int? poId, String? moRef, double? endCounter}) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId/switch-mo'),
              headers: _authHeaders(),
              body: jsonEncode({
                'po_id': ?poId,
                'mo_ref': ?moRef,
                'end_counter': ?endCounter,
              }))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("switchMo error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// "Floor now": one card per machine (open shift, operator, MO, quality,
  /// alarms). Managers / admins only.
  static Future<Map<String, dynamic>?> fetchFloorNow() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/floor/now'), headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchFloorNow error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// One machine of "Floor now" with the shift's runs, manual checks and reports.
  static Future<Map<String, dynamic>?> fetchFloorMachine(int machineId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/floor/machines/$machineId'), headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchFloorMachine error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Shift with its runs (`runs[]`, each with machine_id / mo_ref / status).
  static Future<Map<String, dynamic>?> fetchShiftDetail(int shiftId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId'), headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchShiftDetail error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// The open shift on a machine (tablet re-attach after an app update).
  /// Returns the same detail shape as [fetchShiftDetail], or null (404/error).
  static Future<Map<String, dynamic>?> fetchMachineActiveShift(int machineId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/machines/$machineId/active-shift'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      if (response.statusCode != 404) {
        _fail(response.statusCode, _detailFrom(response.body));
      }
      return null;
    } catch (e) {
      AppLog.e("fetchMachineActiveShift error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  // --- BUG / SUGGESTION REPORTS -----------------------------------------------

  /// Submit a bug report (text <= 2000 chars, up to 3 base64 attachments).
  static Future<bool> submitBugReport({
    required String text,
    String source = 'web',
    List<Map<String, String>> attachments = const [],
  }) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/bug-reports'),
              headers: _authHeaders(),
              body: jsonEncode({
                'text': text,
                'source': source,
                'attachments': attachments,
              }))
          .timeout(const Duration(seconds: 60));
      if (response.statusCode == 200) return true;
      _fail(response.statusCode, _detailFrom(response.body));
      return false;
    } catch (e) {
      AppLog.e("submitBugReport error: $e");
      _fail(null, e.toString());
      return false;
    }
  }

  /// Review board (manager / admin): all bug reports, newest first.
  static Future<List<dynamic>?> fetchBugReports() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/bug-reports'), headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchBugReports error: $e");
      return null;
    }
  }

  /// Raw bytes of one bug-report attachment (for inline preview).
  static Future<Uint8List?> fetchBugAttachment(int reportId, int attachmentId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/bug-reports/$reportId/attachments/$attachmentId'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        return response.bodyBytes;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchBugAttachment error: $e");
      return null;
    }
  }

  /// Set status (IN_PROGRESS | RESOLVED) with an optional note.
  static Future<Map<String, dynamic>?> resolveBugReport(
      int reportId, {required String status, String? note}) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/bug-reports/$reportId/resolve'),
              headers: _authHeaders(),
              body: jsonEncode({'status': status, 'note': note}))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("resolveBugReport error: $e");
      return null;
    }
  }

  // --- RUNS & AUDIT (web console) --------------------------------------------

  /// List v2 shifts for the run timeline. [status] may be `active` (open) or an
  /// exact status (`IN_PROGRESS`, `AUTO_CLOSED`, `CLOSED`).
  static Future<List<dynamic>?> fetchV2Shifts({String? status, int? machineId}) async {
    try {
      final q = <String, String>{
        if (status != null && status.isNotEmpty) 'status': status,
        if (machineId != null) 'machine_id': '$machineId',
      };
      var uri = Uri.parse('$effectiveBaseUrl/v2/shifts');
      if (q.isNotEmpty) uri = uri.replace(queryParameters: q);
      final response = await _httpClient.get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchV2Shifts error: $e");
      return null;
    }
  }

  /// Audit trail (`run_change_log`) for one production run.
  static Future<List<dynamic>?> fetchRunChanges(int runId) async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/runs/$runId/changes'), headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchRunChanges error: $e");
      return null;
    }
  }

  /// Manual QC checks for one production run.
  static Future<List<dynamic>?> fetchRunManualChecks(int runId) async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/v2/quality/manual-checks?run_id=$runId'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchRunManualChecks error: $e");
      return null;
    }
  }

  /// Supervisor correction: reassign a run's MO and/or machine (reason mandatory).
  static Future<Map<String, dynamic>?> reassignRun(
    int runId, {
    int? poId,
    String? moRef,
    int? machineId,
    required String reason,
  }) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/runs/$runId/reassign'),
        headers: _authHeaders(),
        body: jsonEncode({
          'po_id': ?poId,
          'mo_ref': ?moRef,
          'machine_id': ?machineId,
          'reason': reason,
        }),
      ).timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("reassignRun error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// (admin) Samples still unlinked or flagged (MO_MISMATCH etc.).
  /// True totals behind the unlinked-samples card (the list itself is capped).
  static Future<Map<String, dynamic>?> fetchUnlinkedSummary() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/quality/unlinked-summary'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchUnlinkedSummary error: $e");
      return null;
    }
  }

  static Future<List<dynamic>?> fetchUnlinkedSamples() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/quality/unlinked-samples'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 15));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchUnlinkedSamples error: $e");
      return null;
    }
  }

  /// (admin) Re-run shift/run resolution over unlinked samples.
  static Future<Map<String, dynamic>?> relinkUnlinkedSamples() async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/quality/relink'),
              headers: _authHeaders())
          .timeout(const Duration(seconds: 30));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("relinkUnlinkedSamples error: $e");
      return null;
    }
  }

  /// Move the open shift to another machine (same MO unless [poId] is given).
  /// Returns the shift with its new `run` + `specs`, or null (see [lastApiDetail]).
  static Future<Map<String, dynamic>?> changeMachine(int shiftId,
      {required int machineId, int? poId, double? endCounter}) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/shifts/$shiftId/change-machine'),
              headers: _authHeaders(),
              body: jsonEncode({
                'machine_id': machineId,
                'po_id': ?poId,
                'end_counter': ?endCounter,
              }))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("changeMachine error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Void (never delete) a manual QC check.
  static Future<bool> voidManualCheck(int checkId, String reason) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/quality/manual-checks/$checkId/void'),
              headers: _authHeaders(), body: jsonEncode({'reason': reason}))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) return true;
      _fail(response.statusCode, _detailFrom(response.body));
      return false;
    } catch (e) {
      AppLog.e("voidManualCheck error: $e");
      _fail(null, e.toString());
      return false;
    }
  }

  // --- offline queue for manual QC checks (idempotent via client_check_id) ---
  static const _qcQueueKey = 'qc_check_queue';

  static Future<List<Map<String, dynamic>>> pendingManualChecks() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_qcQueueKey);
    if (raw == null || raw.isEmpty) return [];
    try {
      return (jsonDecode(raw) as List).cast<Map<String, dynamic>>();
    } catch (_) {
      return [];
    }
  }

  static Future<void> _savePendingChecks(List<Map<String, dynamic>> items) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_qcQueueKey, jsonEncode(items));
  }

  /// Submit a QC check; on a network failure keep it in the local queue so it is
  /// never lost. Returns the saved check, or null when it was only queued/failed.
  static Future<Map<String, dynamic>?> submitManualCheckQueued(
      Map<String, dynamic> payload) async {
    final item = {
      ...payload,
      'client_check_id': payload['client_check_id'] ??
          '${DateTime.now().microsecondsSinceEpoch}-${payload.hashCode}',
      'measured_at': payload['measured_at'] ?? DateTime.now().toUtc().toIso8601String(),
    };
    final saved = await submitManualCheck(item);
    if (saved != null) return saved;
    // A 4xx is a real rejection (closed shift, empty check): do not queue it.
    final status = lastApiStatus;
    if (status != null && status >= 400 && status < 500) return null;
    final queue = await pendingManualChecks();
    queue.add(item);
    await _savePendingChecks(queue);
    return null;
  }

  /// Re-send queued checks (call when the QC screen opens / connectivity returns).
  /// Returns how many were delivered.
  static Future<int> flushManualCheckQueue() async {
    final queue = await pendingManualChecks();
    if (queue.isEmpty) return 0;
    final remaining = <Map<String, dynamic>>[];
    var sent = 0;
    for (final item in queue) {
      final r = await submitManualCheck(item);
      if (r != null) {
        sent++;
      } else {
        final status = lastApiStatus;
        // keep only network failures / 5xx; drop permanently rejected items
        if (status == null || status >= 500) remaining.add(item);
      }
    }
    await _savePendingChecks(remaining);
    return sent;
  }

  static Future<List<dynamic>?> fetchShiftSessions(
      {int? machineId, String? status}) async {
    try {
      final qp = <String, String>{
        if (machineId != null) 'machine_id': '$machineId',
        'status': ?status,
      };
      final uri = Uri.parse('$effectiveBaseUrl/v2/shifts')
          .replace(queryParameters: qp.isEmpty ? null : qp);
      final response = await _httpClient.get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchShiftSessions error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<Map<String, dynamic>?> submitManualCheck(
      Map<String, dynamic> payload) async {
    try {
      final response = await _httpClient
          .post(Uri.parse('$effectiveBaseUrl/v2/quality/manual-check'),
              headers: _authHeaders(), body: jsonEncode(payload))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("submitManualCheck error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  static Future<List<dynamic>?> fetchManualChecks({int? shiftId, int? moId}) async {
    try {
      final qp = <String, String>{
        if (shiftId != null) 'shift_id': '$shiftId',
        if (moId != null) 'mo_id': '$moId',
      };
      final uri = Uri.parse('$effectiveBaseUrl/v2/quality/manual-checks')
          .replace(queryParameters: qp.isEmpty ? null : qp);
      final response = await _httpClient
          .get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as List<dynamic>;
      }
      _fail(response.statusCode, _detailFrom(response.body));
      return null;
    } catch (e) {
      AppLog.e("fetchManualChecks error: $e");
      _fail(null, e.toString());
      return null;
    }
  }

  /// Consolidated dashboard summary (machines, orders, KPIs, ingestion heartbeat).
  static Future<Map<String, dynamic>?> fetchDashboardSummary() async {
    try {
      final response = await _httpClient
          .get(Uri.parse('$effectiveBaseUrl/v2/dashboard/summary'))
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return jsonDecode(response.body) as Map<String, dynamic>;
      }
      return null;
    } catch (e) {
      AppLog.e("fetchDashboardSummary error: $e");
      return null;
    }
  }

  // --- QUALITY MANAGEMENT (NCR + quarantine) ---------------------------------

  static Future<List<Ncr>?> listNcrs({int? poId, String? status, bool openOnly = false}) async {
    try {
      var uri = Uri.parse('$effectiveBaseUrl/v2/quality/ncrs');
      final params = <String, String>{
        if (poId != null) 'po_id': '$poId',
        'status': ?status,
        if (openOnly) 'open_only': 'true',
      };
      uri = uri.replace(queryParameters: params);
      final response = await _httpClient.get(uri, headers: _authHeaders())
          .timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return (jsonDecode(response.body) as List<dynamic>)
            .map((e) => Ncr.fromJson(e as Map<String, dynamic>))
            .toList();
      }
      return null;
    } catch (e) {
      AppLog.e("listNcrs error: $e");
      return null;
    }
  }

  static Future<Ncr?> createNcr({
    required int poId, required String description,
    String? correctiveAction, String severity = 'MINOR',
    int? machineId, int? runId,
  }) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/quality/ncrs'),
        headers: _authHeaders(),
        body: jsonEncode({
          'po_id': poId, 'description': description,
          'corrective_action': correctiveAction, 'severity': severity,
          'machine_id': machineId, 'run_id': runId,
        }),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return Ncr.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
      }
      AppLog.w("createNcr failed: ${response.statusCode} ${response.body}");
      return null;
    } catch (e) {
      AppLog.e("createNcr error: $e");
      return null;
    }
  }

  static Future<String?> closeNcr(int ncrId, String closingRemarks) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/quality/ncrs/$ncrId/close'),
        headers: _authHeaders(),
        body: jsonEncode({'closing_remarks': closingRemarks}),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) return null;
      return 'Close failed: ${response.statusCode} ${response.body}';
    } catch (e) {
      return 'Close failed: $e';
    }
  }

  static Future<String?> reopenNcr(int ncrId) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/quality/ncrs/$ncrId/reopen'),
        headers: _authHeaders(),
        body: jsonEncode({'remarks': 'reopened'}),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) return null;
      return 'Reopen failed: ${response.statusCode}';
    } catch (e) {
      return 'Reopen failed: $e';
    }
  }

  static Future<QuarantineSummary?> fetchOrderQuarantine(int poId) async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/v2/orders/$poId/quarantine'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) {
        return QuarantineSummary.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
      }
      return null;
    } catch (e) {
      AppLog.e("fetchOrderQuarantine error: $e");
      return null;
    }
  }

  static Future<String?> createQuarantineResolution({
    required int poId, required String kind, required int boxes,
    double? dryWeightKg, String? reasonCode, String? notes, int? ncrId,
  }) async {
    try {
      final response = await _httpClient.post(
        Uri.parse('$effectiveBaseUrl/v2/quality/quarantine-resolutions'),
        headers: _authHeaders(),
        body: jsonEncode({
          'po_id': poId, 'kind': kind, 'boxes': boxes,
          'dry_weight_kg': dryWeightKg, 'reason_code': reasonCode,
          'notes': notes, 'ncr_id': ncrId,
        }),
      ).timeout(const Duration(seconds: 20));
      if (response.statusCode == 200) return null;
      // Surface the server's business-rule detail (e.g. remaining balance).
      String detail = 'Failed';
      try {
        final body = jsonDecode(response.body) as Map<String, dynamic>;
        detail = body['detail']?.toString() ?? detail;
      } catch (_) {}
      return '$detail (${response.statusCode})';
    } catch (e) {
      return 'Failed: $e';
    }
  }

  static Future<List<OrderQualityFlag>?> fetchOrderQualityFlags() async {
    try {
      final response = await _httpClient.get(
        Uri.parse('$effectiveBaseUrl/v2/orders/quality-flags'),
        headers: _authHeaders(),
      ).timeout(const Duration(seconds: 25));
      if (response.statusCode == 200) {
        return (jsonDecode(response.body) as List<dynamic>)
            .map((e) => OrderQualityFlag.fromJson(e as Map<String, dynamic>))
            .toList();
      }
      return null;
    } catch (e) {
      AppLog.e("fetchOrderQualityFlags error: $e");
      return null;
    }
  }
}
