// auth_screen.dart
import 'dart:math' as math;
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';
import '../models.dart';
import '../app_state.dart';
import '../api_service.dart';
import '../update_checker.dart';
import '../core/responsive_layout.dart';
import 'mobile/operator_screen.dart';
import 'mobile/admin_screen.dart';
import 'mobile/about_screen.dart';
import 'web/web_shell.dart';
import 'server_config_screen.dart';
import '../core/offline_auth.dart';
import '../theme/theme_mode_button.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:production_app/utils/snack.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});
  @override 
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _nameController = TextEditingController();
  final _passController = TextEditingController();
  bool _isLoadingData = false;
  int _logoTaps = 0;
  DateTime _lastLogoTap = DateTime.fromMillisecondsSinceEpoch(0);

  void _onLogoTap() {
    final now = DateTime.now();
    if (now.difference(_lastLogoTap) > const Duration(seconds: 3)) {
      _logoTaps = 0;
    }
    _lastLogoTap = now;
    _logoTaps++;
    if (_logoTaps >= 5) {
      _logoTaps = 0;
      _openServerSettings();
    }
  }

  void _openServerSettings() {
    Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => const ServerConfigScreen(editMode: true)),
    );
  }

  /// Shared navigation into the app shell (online or offline entry).
  void _enterShell(User user) {
    Navigator.pushReplacement(
      context,
      MaterialPageRoute(
        builder: (c) => ResponsiveLayout(
          currentUser: user,
          mobileBuilder: (ctx, u) => u.role == UserRole.operator
              ? ReportPage(operator: u)
              : AdminDashboard(currentUser: u),
          desktopBuilder: (ctx, u) => u.role == UserRole.operator
              ? ReportPage(operator: u)
              : WebShell(currentUser: u),
        ),
      ),
    );
  }

  @override
  void initState() {
    super.initState();
    // Check for app updates after the first frame is rendered
    if (!kIsWeb) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        UpdateChecker.checkForUpdate(context);
      });
    }
  }

  // Функция для входа
  Future<void> _login() async {
    try {
      String username = _nameController.text;
      String password = _passController.text;
      
      // ── First-Launch / Offline Setup Interceptor ──────────────────────────
      // If username is 'superadmin', password is empty, AND no server URL has
      // been saved yet → redirect to ServerConfigScreen so the admin can
      // configure the server before any network calls are made.
      // Once a server URL is saved this branch is permanently disabled,
      // forcing all subsequent logins through normal server authentication.
      if (username == "superadmin" && password.isEmpty) {
        final isConfigured = await ApiService.isServerConfigured();

        if (!isConfigured) {
          // No server configured yet → open the setup screen.
          if (mounted) {
            Navigator.push(
              context,
              MaterialPageRoute(builder: (_) => const ServerConfigScreen()),
            );
          }
          return;
        }

        // Server IS configured → fall through to normal login below.
        // The passwordless bypass is now disabled; superadmin must authenticate
        // against the server like any other user.
      }

      setState(() => _isLoadingData = true);

      // 1. Пробуем авторизоваться через сервер
      final loginResponse = await ApiService.login(username, password);
      
      if (loginResponse != null && loginResponse['status'] == 'success') {
        // Успешная авторизация на сервере
        await AppData.loadDataFromServer(forceSync: true);

        if (!mounted) return;
        setState(() => _isLoadingData = false);

        // Определяем роль и навигируем
        int? roleId = loginResponse['role_id'];
        UserRole role = _mapRoleIdToRole(roleId);

        final user = User(
          name: username,
          password: password,
          email: loginResponse['email'] ?? "",
          role: role,
          canModifyPO: role == UserRole.superAdmin || role == UserRole.manager,
        );

        await ApiService.saveUser(user);

        // Device-bound offline login: cache a password verifier + profile so
        // this device can log in while the server is unreachable.
        try {
          await OfflineAuth.cacheCredentials(
            username: username,
            password: password,
            userJson: {
              'username': username,
              'email': loginResponse['email'] ?? '',
              'role_id': roleId,
            },
          );
        } catch (_) {}

        if (mounted) _enterShell(user);
        return;
      }

      // 2. Server unreachable? Try the device-bound offline login (verifies the
      //    password against the PBKDF2 verifier stored at the last online login
      //    on this device). Wrong credentials stay rejected.
      final reachable = await ApiService.isServerReachable();
      if (!reachable) {
        final cached = await OfflineAuth.verifyOffline(username, password);
        if (cached != null) {
          final offlineUser = User(
            name: username,
            password: password,
            email: cached['email']?.toString() ?? '',
            role: _mapRoleIdToRole(cached['role_id'] as int?),
            canModifyPO: false,
          );
          AppData.usingFallbackData = true; // orange OFFLINE banner
          await ApiService.saveUser(offlineUser);
          if (mounted) {
            setState(() => _isLoadingData = false);
            _enterShell(offlineUser);
          }
          return;
        }
        if (mounted) {
          setState(() => _isLoadingData = false);
          ScaffoldMessenger.of(context).replaceSnackBar(
            SnackBar(
              content: const Text(
                'Server unreachable. Log in online once on this device to enable offline access.'),
              backgroundColor: Colors.orange,
              action: SnackBarAction(
                label: 'Server',
                textColor: Colors.white,
                onPressed: _openServerSettings,
              ),
            ),
          );
        }
        return;
      }

      // 3. Server is reachable but rejected the credentials.
      if (mounted) {
        setState(() => _isLoadingData = false);
        ScaffoldMessenger.of(context).replaceSnackBar(
          const SnackBar(
            content: Text("Invalid Username or Password"),
            backgroundColor: Colors.redAccent,
          ),
        );
      }

    } catch (e) {
      if (mounted) {
        setState(() => _isLoadingData = false);
        ScaffoldMessenger.of(context).replaceSnackBar(
          SnackBar(
            content: Text("Error: $e"), 
            backgroundColor: Colors.redAccent
          )
        );
      }
    }
  }

  /// Конвертирует role_id с сервера в UserRole
  UserRole _mapRoleIdToRole(int? roleId) {
    switch (roleId) {
      case 1:
        return UserRole.superAdmin;
      case 2:
        return UserRole.manager;
      case 3:
        return UserRole.operator;
      default:
        return UserRole.operator;
    }
  }

  // Принудительная синхронизация по кнопке
  Future<void> _forceSync() async {
    setState(() => _isLoadingData = true);
    // Передаем forceSync: true, чтобы проигнорировать проверку версии
    bool success = await AppData.loadDataFromServer(forceSync: true);
    if (!mounted) return;
    setState(() => _isLoadingData = false);
    
    ScaffoldMessenger.of(context).replaceSnackBar(
      SnackBar(
        content: Text(success ? "Data fully updated!" : "Server unreachable, using local cache."),
        backgroundColor: success ? Colors.green : Colors.orange,
      )
    );
  }

  void _showResetPasswordDialog() {
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text("Reset Password"),
        content: const TextField(
          decoration: InputDecoration(
            labelText: "Enter your registered Email",
            prefixIcon: Icon(Icons.email)
          )
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text("CANCEL")),
          ElevatedButton(
            onPressed: () {
              Navigator.pop(ctx);
              ScaffoldMessenger.of(context).replaceSnackBar(
                const SnackBar(content: Text("Reset link sent!"), backgroundColor: Colors.green)
              );
            }, 
            child: const Text("SEND")
          ),
        ],
      )
    );
  }

  // --- Look: two designs that follow the app theme (light / dark) ----------
  bool get _dark => Theme.of(context).brightness == Brightness.dark;
  Color get _accent => _dark ? const Color(0xFF4CC9FF) : const Color(0xFF5A35C8);
  Color get _titleColor => _dark ? Colors.white : const Color(0xFF241A4F);
  Color get _mutedColor => _dark ? const Color(0xFF8F88B8) : const Color(0xFF8C88A3);
  Color get _toolColor => _dark ? const Color(0xFF8E86B8) : const Color(0xFF9A97AC);

  @override
  Widget build(BuildContext context) {
    final dark = _dark;
    return Scaffold(
      body: Stack(
        children: [
          Positioned.fill(child: CustomPaint(painter: _LoginBackgroundPainter(dark: dark))),
          SafeArea(
            child: Center(
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(24, 24, 24, 48),
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 400),
                  child: Container(
                    padding: const EdgeInsets.fromLTRB(28, 12, 28, 24),
                    decoration: BoxDecoration(
                      color: dark ? Colors.white.withValues(alpha: 0.06) : Colors.white,
                      borderRadius: BorderRadius.circular(28),
                      border: dark
                          ? Border.all(color: const Color(0xFFAA96FF).withValues(alpha: 0.28))
                          : null,
                      boxShadow: [
                        BoxShadow(
                          color: dark
                              ? const Color(0xFF6E50FF).withValues(alpha: 0.18)
                              : const Color(0xFF281964).withValues(alpha: 0.12),
                          blurRadius: 40,
                          offset: dark ? Offset.zero : const Offset(0, 12),
                        ),
                      ],
                    ),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        _buildTools(),
                        _isLoadingData ? _buildLoadingState() : _buildLoginForm(),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 12,
            child: SafeArea(top: false, child: _buildVersionLabel()),
          ),
        ],
      ),
    );
  }

  /// Small service buttons in the card's corner: About, force sync, server
  /// settings, theme.
  Widget _buildTools() {
    final hidden = _isLoadingData;
    Widget tool(IconData icon, String tip, VoidCallback onTap) => IconButton(
          icon: Icon(icon, size: 21, color: _toolColor),
          tooltip: tip,
          visualDensity: VisualDensity.compact,
          onPressed: onTap,
        );
    return SizedBox(
      height: 40,
      child: hidden
          ? null
          : Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                tool(Icons.info_outline, 'About App', () {
                  Navigator.push(
                    context,
                    MaterialPageRoute(builder: (context) => const AboutScreen()),
                  );
                }),
                tool(Icons.sync, 'Force Update Data', _forceSync),
                tool(Icons.dns_outlined, 'Server Settings', _openServerSettings),
                ThemeModeButton(color: _toolColor),
              ],
            ),
    );
  }

  Widget _buildVersionLabel() {
    return FutureBuilder<PackageInfo>(
      future: PackageInfo.fromPlatform(),
      builder: (context, snap) {
        final info = snap.data;
        if (info == null) return const SizedBox.shrink();
        return Text(
          'v${info.version} · build ${info.buildNumber}',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 12, color: _dark ? const Color(0xFF6E6894) : const Color(0xFF9C99AE)),
        );
      },
    );
  }

  Widget _buildLoadingState() {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 24),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          CircularProgressIndicator(color: _accent),
          const SizedBox(height: 24),
          Text("Syncing with Server...",
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.w500, color: _titleColor)),
          const SizedBox(height: 8),
          Text("Checking data versions",
              textAlign: TextAlign.center, style: TextStyle(color: _mutedColor, fontSize: 12)),
        ],
      ),
    );
  }

  InputDecoration _fieldDecoration(String label, IconData icon) {
    final dark = _dark;
    final border = OutlineInputBorder(
      borderRadius: BorderRadius.circular(14),
      borderSide: BorderSide(
        color: dark ? const Color(0xFFAA96FF).withValues(alpha: 0.22) : const Color(0xFFE3E1EC),
      ),
    );
    return InputDecoration(
      labelText: label,
      labelStyle: TextStyle(color: dark ? const Color(0xFF8C86AE) : const Color(0xFF8D8AA0)),
      floatingLabelStyle: TextStyle(color: _accent),
      prefixIcon: Icon(icon, color: dark ? const Color(0xFF7FD4FF) : const Color(0xFF7A7590)),
      filled: true,
      fillColor: dark ? Colors.white.withValues(alpha: 0.06) : const Color(0xFFF4F3F8),
      border: border,
      enabledBorder: border,
      focusedBorder: border.copyWith(borderSide: BorderSide(color: _accent, width: 1.6)),
    );
  }

  Widget _buildLoginForm() {
    final dark = _dark;
    final inputStyle = TextStyle(fontSize: 16, color: dark ? Colors.white : const Color(0xFF1E1A2E));
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        GestureDetector(
          onTap: _onLogoTap,
          child: ClipRRect(
            borderRadius: BorderRadius.circular(20),
            child: Image.asset('assets/branding/app_icon.png', width: 92, height: 92),
          ),
        ),
        const SizedBox(height: 14),
        Text("Production Log",
            style: TextStyle(fontSize: 25, fontWeight: FontWeight.bold, color: _titleColor)),
        const SizedBox(height: 2),
        Text("PROFILTER TECHNOLOGY",
            style: TextStyle(fontSize: 12.5, letterSpacing: 1.6, color: _mutedColor)),
        const SizedBox(height: 24),
        Align(
          alignment: Alignment.centerLeft,
          child: Text("Sign in to continue",
              style: TextStyle(fontSize: 15, color: dark ? const Color(0xFFB9B3D9) : const Color(0xFF555555))),
        ),
        const SizedBox(height: 14),
        TextField(
          controller: _nameController,
          style: inputStyle,
          cursorColor: _accent,
          decoration: _fieldDecoration("Username", Icons.person),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _passController,
          obscureText: true,
          style: inputStyle,
          cursorColor: _accent,
          decoration: _fieldDecoration("Password", Icons.lock),
          onSubmitted: (_) => _login(),
        ),
        const SizedBox(height: 20),
        _GradientButton(
          label: "LOG IN",
          colors: dark
              ? const [Color(0xFF20BFFF), Color(0xFF7A5CFF)]
              : const [Color(0xFF5A35C8), Color(0xFF3F6BF0)],
          glow: dark ? const Color(0xFF50A0FF) : const Color(0xFF503CC8),
          onPressed: _login,
        ),
        const SizedBox(height: 10),
        TextButton(
          onPressed: _showResetPasswordDialog,
          child: Text("Forgot password?", style: TextStyle(color: _accent, fontWeight: FontWeight.w500)),
        ),
      ],
    );
  }
}

class _GradientButton extends StatelessWidget {
  const _GradientButton({
    required this.label,
    required this.colors,
    required this.glow,
    required this.onPressed,
  });

  final String label;
  final List<Color> colors;
  final Color glow;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(14),
        gradient: LinearGradient(colors: colors),
        boxShadow: [BoxShadow(color: glow.withValues(alpha: 0.35), blurRadius: 20, offset: const Offset(0, 6))],
      ),
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          borderRadius: BorderRadius.circular(14),
          onTap: onPressed,
          child: SizedBox(
            height: 52,
            width: double.infinity,
            child: Center(
              child: Text(label,
                  style: const TextStyle(
                      color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold, letterSpacing: 1)),
            ),
          ),
        ),
      ),
    );
  }
}

/// Login background. Dark: deep purple with a faint grid and two glowing
/// chart lines (as in the app icon). Light: soft lavender gradient.
class _LoginBackgroundPainter extends CustomPainter {
  _LoginBackgroundPainter({required this.dark});

  final bool dark;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    if (!dark) {
      canvas.drawRect(
        rect,
        Paint()
          ..shader = const LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Color(0xFFF7F5FD), Color(0xFFECEAF6)],
          ).createShader(rect),
      );
      return;
    }
    canvas.drawRect(
      rect,
      Paint()
        ..shader = const RadialGradient(
          center: Alignment(0, -0.64),
          radius: 1.2,
          colors: [Color(0xFF30226A), Color(0xFF170F36), Color(0xFF0C0920)],
          stops: [0, 0.55, 1],
        ).createShader(rect),
    );
    final grid = Paint()
      ..color = const Color(0xFF8C78FF).withValues(alpha: 0.07)
      ..strokeWidth = 1;
    const step = 44.0;
    for (double x = 0; x <= size.width; x += step) {
      canvas.drawLine(Offset(x, 0), Offset(x, size.height), grid);
    }
    for (double y = 0; y <= size.height; y += step) {
      canvas.drawLine(Offset(0, y), Offset(size.width, y), grid);
    }
    void wave(double baseY, double amp, Color color, double alpha) {
      final path = Path()..moveTo(0, baseY);
      for (double x = 0; x <= size.width; x += 4) {
        path.lineTo(x, baseY + amp * math.sin(x / size.width * 4 * math.pi));
      }
      canvas.drawPath(
        path,
        Paint()
          ..color = color.withValues(alpha: alpha * 0.35)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 6
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 6),
      );
      canvas.drawPath(
        path,
        Paint()
          ..color = color.withValues(alpha: alpha)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2,
      );
    }
    final top = size.height * 0.16;
    wave(top, 18, const Color(0xFF3FC6FF), 0.45);
    wave(top + 28, 12, const Color(0xFFFF4FA0), 0.3);
  }

  @override
  bool shouldRepaint(covariant _LoginBackgroundPainter old) => old.dark != dark;
}

/// Bootstraps the app: restores a persisted session (token + user) before
/// deciding whether to show the login screen or the main shell.
class SessionGate extends StatefulWidget {
  const SessionGate({super.key});
  @override
  State<SessionGate> createState() => _SessionGateState();
}

class _SessionGateState extends State<SessionGate> {
  bool _loading = true;
  User? _user;

  @override
  void initState() {
    super.initState();
    _restore();
  }

  Future<void> _restore() async {
    final token = ApiService.authToken;
    final user = await ApiService.loadSavedUser();
    final hasSession = token != null && token.isNotEmpty && user != null;
    if (!mounted) return;
    if (hasSession) {
      // Sync real data on restore (also re-validates the token against the
      // server). A 401 is handled by ApiService._fail -> onUnauthorized, which
      // clears the token; in that case we fall through to the login screen.
      await AppData.loadDataFromServer();
    }
    if (!mounted) return;
    final stillAuthed =
        ApiService.authToken != null && ApiService.authToken!.isNotEmpty;
    setState(() {
      _user = (hasSession && stillAuthed) ? user : null;
      _loading = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }
    final user = _user;
    if (user == null) return const LoginScreen();
    return ResponsiveLayout(
      currentUser: user,
      mobileBuilder: (ctx, u) => u.role == UserRole.operator
          ? ReportPage(operator: u)
          : AdminDashboard(currentUser: u),
      desktopBuilder: (ctx, u) => u.role == UserRole.operator
          ? ReportPage(operator: u)
          : WebShell(currentUser: u),
    );
  }
}