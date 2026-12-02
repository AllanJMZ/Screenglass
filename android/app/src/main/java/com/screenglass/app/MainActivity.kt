package com.screenglass.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.screenglass.app.capture.ScreenCaptureService
import com.screenglass.app.capture.VideoEncoder
import com.screenglass.app.control.ScreenglassInputService
import com.screenglass.app.databinding.ActivityMainBinding
import com.screenglass.app.model.ConnectionMode
import com.screenglass.app.model.StreamConfig
import com.screenglass.app.transport.DiscoveryBeacon
import java.util.UUID
import kotlin.math.min
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var deviceId: String
    private var discoveryBeacon: DiscoveryBeacon? = null
    private var isStreaming = false
    private var lastWifiHost: String = "192.168.1.100"

    private val notificationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) {
        launchMediaProjectionPrompt()
    }

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val data = result.data ?: return@registerForActivityResult
        if (result.resultCode == RESULT_OK) {
            startCaptureService(result.resultCode, data)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        loadSavedPreferences()

        binding.connectionModeGroup.setOnCheckedChangeListener { _, checkedId ->
            when (checkedId) {
                R.id.radioUsb -> {
                    val currentText = binding.hostInput.text.toString().trim()
                    if (currentText.isNotEmpty() && currentText != "127.0.0.1") {
                        lastWifiHost = currentText
                    }
                    binding.hostInput.setText("127.0.0.1")
                }

                R.id.radioWifi -> {
                    if (binding.hostInput.text.toString().trim() == "127.0.0.1") {
                        binding.hostInput.setText(lastWifiHost)
                    }
                }
            }
            updateConnectionFieldsVisibility()
            savePreferences()
        }

        binding.toggleStreamButton.setOnClickListener {
            savePreferences()
            if (isStreaming) {
                stopCaptureService()
            } else {
                requestPermissionsAndStart()
            }
        }

        binding.enableControlButton.setOnClickListener {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }

        discoveryBeacon = DiscoveryBeacon(
            deviceId = deviceId,
            streamPortProvider = {
                binding.portInput.text.toString().toIntOrNull() ?: StreamConfig.DEFAULT_PORT
            },
            isStreamingProvider = { isStreaming },
        )
    }

    override fun onResume() {
        super.onResume()
        val enabled = ScreenglassInputService.isEnabled()
        binding.controlStatusText.setText(
            if (enabled) R.string.control_enabled else R.string.control_disabled,
        )
    }

    override fun onStart() {
        super.onStart()
        isStreaming = ScreenCaptureService.isRunning
        binding.toggleStreamButton.setText(if (isStreaming) R.string.action_stop else R.string.action_start)
        ScreenCaptureService.stateListener = { streaming, message ->
            isStreaming = streaming
            binding.toggleStreamButton.setText(if (streaming) R.string.action_stop else R.string.action_start)
            binding.statusText.text = message
        }
        discoveryBeacon?.start()
    }

    override fun onStop() {
        ScreenCaptureService.stateListener = null
        savePreferences()
        discoveryBeacon?.stop()
        super.onStop()
    }

    private fun loadSavedPreferences() {
        val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
        deviceId = prefs.getString(KEY_DEVICE_ID, null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString(KEY_DEVICE_ID, it).apply()
        }

        lastWifiHost = prefs.getString(KEY_WIFI_HOST, "192.168.1.100") ?: "192.168.1.100"
        val savedPort = prefs.getInt(KEY_PORT, StreamConfig.DEFAULT_PORT)
        val savedMode = prefs.getString(KEY_MODE, ConnectionMode.WIFI.wireValue)

        binding.portInput.setText(savedPort.toString())
        when (savedMode) {
            ConnectionMode.USB.wireValue -> {
                binding.radioUsb.isChecked = true
                binding.hostInput.setText("127.0.0.1")
            }

            ConnectionMode.BLUETOOTH.wireValue -> {
                binding.radioBluetooth.isChecked = true
                binding.hostInput.setText(lastWifiHost)
            }

            else -> {
                binding.radioWifi.isChecked = true
                binding.hostInput.setText(lastWifiHost)
            }
        }
        updateConnectionFieldsVisibility()
    }

    private fun updateConnectionFieldsVisibility() {
        val showNetworkFields = selectedMode() == ConnectionMode.WIFI
        binding.hostInput.visibility = if (showNetworkFields) View.VISIBLE else View.GONE
        binding.portInput.visibility = if (showNetworkFields) View.VISIBLE else View.GONE
    }

    private fun savePreferences() {
        val mode = selectedMode()
        val rawHost = binding.hostInput.text.toString().trim()
        if (mode != ConnectionMode.USB && rawHost.isNotEmpty() && rawHost != "127.0.0.1") {
            lastWifiHost = rawHost
        }
        val port = binding.portInput.text.toString().toIntOrNull() ?: StreamConfig.DEFAULT_PORT

        getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
            .edit()
            .putString(KEY_WIFI_HOST, lastWifiHost)
            .putInt(KEY_PORT, port)
            .putString(KEY_MODE, mode.wireValue)
            .apply()
    }

    private fun requestPermissionsAndStart() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                return
            }
        }
        launchMediaProjectionPrompt()
    }

    private fun launchMediaProjectionPrompt() {
        val projectionManager = getSystemService(MediaProjectionManager::class.java)
        projectionLauncher.launch(projectionManager.createScreenCaptureIntent())
    }

    private fun startCaptureService(resultCode: Int, data: Intent) {
        val mode = selectedMode()
        val host = if (mode == ConnectionMode.USB) {
            "127.0.0.1"
        } else {
            binding.hostInput.text.toString().trim()
        }
        val port = binding.portInput.text.toString().toIntOrNull() ?: StreamConfig.DEFAULT_PORT
        val (targetWidth, targetHeight) = computeTargetResolution(maxShortEdge = 1080)
        val dpi = resources.displayMetrics.densityDpi

        val serviceIntent = Intent(this, ScreenCaptureService::class.java).apply {
            action = ScreenCaptureService.ACTION_START
            putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, resultCode)
            putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, data)
            putExtra(ScreenCaptureService.EXTRA_HOST, host)
            putExtra(ScreenCaptureService.EXTRA_PORT, port)
            putExtra(ScreenCaptureService.EXTRA_MODE, mode.wireValue)
            putExtra(ScreenCaptureService.EXTRA_WIDTH, targetWidth)
            putExtra(ScreenCaptureService.EXTRA_HEIGHT, targetHeight)
            putExtra(ScreenCaptureService.EXTRA_FPS, 60)
            putExtra(ScreenCaptureService.EXTRA_DPI, dpi)
            putExtra(ScreenCaptureService.EXTRA_DEVICE_ID, deviceId)
        }

        ContextCompat.startForegroundService(this, serviceIntent)
        isStreaming = true
        binding.toggleStreamButton.setText(R.string.action_stop)
        binding.statusText.text =
            "Estado: transmitiendo ${targetWidth}x${targetHeight} (${mode.wireValue} -> $host:$port)"
    }

    private fun stopCaptureService() {
        val stopIntent = Intent(this, ScreenCaptureService::class.java).apply {
            action = ScreenCaptureService.ACTION_STOP
        }
        startService(stopIntent)
        isStreaming = false
        binding.toggleStreamButton.setText(R.string.action_start)
        binding.statusText.setText(R.string.status_idle)
    }

    private fun computeTargetResolution(maxShortEdge: Int): Pair<Int, Int> {
        val (rawWidth, rawHeight) = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = windowManager.currentWindowMetrics.bounds
            bounds.width() to bounds.height()
        } else {
            val metrics = resources.displayMetrics
            metrics.widthPixels to metrics.heightPixels
        }

        val shortEdge = min(rawWidth, rawHeight).coerceAtLeast(1)
        val scale = if (shortEdge > maxShortEdge) maxShortEdge.toFloat() / shortEdge else 1.0f

        val scaledWidth = VideoEncoder.alignTo16((rawWidth * scale).roundToInt())
        val scaledHeight = VideoEncoder.alignTo16((rawHeight * scale).roundToInt())
        return scaledWidth to scaledHeight
    }

    private fun selectedMode(): ConnectionMode = when (binding.connectionModeGroup.checkedRadioButtonId) {
        R.id.radioUsb -> ConnectionMode.USB
        R.id.radioBluetooth -> ConnectionMode.BLUETOOTH
        else -> ConnectionMode.WIFI
    }

    companion object {
        private const val PREFS_NAME = "screenglass_prefs"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_WIFI_HOST = "wifi_host"
        private const val KEY_PORT = "port"
        private const val KEY_MODE = "mode"
    }
}
