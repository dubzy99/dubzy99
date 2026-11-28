package com.tvtune.glass

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ResolveInfo
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.GridLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Glass Home: a home screen for Android TV with frosted-glass tiles.
 * Everything is drawn in code, so there are no extra libraries to maintain.
 * Glass is simulated with translucent fills and light borders. Real blur needs
 * Android 12+, and Philips A1 TVs run Android 11.
 */
class MainActivity : Activity() {

    private val handler = Handler(Looper.getMainLooper())
    private var clockView: TextView? = null
    private var dateView: TextView? = null
    private var grid: GridLayout? = null

    private val ticker = object : Runnable {
        override fun run() {
            updateClock()
            handler.postDelayed(this, 15_000L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(buildRoot())
    }

    override fun onResume() {
        super.onResume()
        populateApps()
        handler.post(ticker)
    }

    override fun onPause() {
        super.onPause()
        handler.removeCallbacks(ticker)
    }

    // A home screen should not exit on Back.
    @Suppress("OVERRIDE_DEPRECATION")
    override fun onBackPressed() {
        // intentionally empty
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun buildRoot(): View {
        val root = FrameLayout(this)
        root.background = GradientDrawable(
            GradientDrawable.Orientation.TL_BR,
            intArrayOf(0xFF0A0E24.toInt(), 0xFF24134F.toInt(), 0xFF0B2A3F.toInt())
        )

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(56), dp(40), dp(56), dp(40))
        }
        column.addView(buildHeader())

        val g = GridLayout(this).apply { columnCount = 5 }
        grid = g
        column.addView(
            g,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = dp(36) }
        )

        val scroll = ScrollView(this).apply {
            isVerticalScrollBarEnabled = false
            isFillViewport = true
            addView(column)
        }
        root.addView(
            scroll,
            FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        )
        return root
    }

    private fun buildHeader(): View {
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        clockView = TextView(this).apply {
            textSize = 64f
            setTextColor(0xFFFFFFFF.toInt())
            typeface = Typeface.create("sans-serif-light", Typeface.NORMAL)
        }
        dateView = TextView(this).apply {
            textSize = 18f
            setTextColor(0xB3FFFFFF.toInt())
        }
        col.addView(clockView)
        col.addView(dateView)
        updateClock()
        return col
    }

    private fun updateClock() {
        val now = Date()
        clockView?.text = SimpleDateFormat("HH:mm", Locale.getDefault()).format(now)
        dateView?.text = SimpleDateFormat("EEEE, d MMMM", Locale.getDefault()).format(now)
    }

    /** Frosted-glass look: translucent fill, light border. Focus gets brighter, with a thicker border. */
    private fun glass(): Drawable {
        fun shape(fill: Int, stroke: Int, strokeWidth: Int) = GradientDrawable().apply {
            cornerRadius = dp(22).toFloat()
            setColor(fill)
            setStroke(strokeWidth, stroke)
        }
        return StateListDrawable().apply {
            addState(
                intArrayOf(android.R.attr.state_focused),
                shape(0x59FFFFFF, 0xE6FFFFFF.toInt(), dp(2))
            )
            addState(intArrayOf(), shape(0x26FFFFFF, 0x40FFFFFF, dp(1)))
        }
    }

    private fun populateApps() {
        val g = grid ?: return
        val hadFocus = g.hasFocus()
        g.removeAllViews()
        val pm = packageManager
        for (ri in queryLaunchables(pm)) {
            g.addView(
                buildTile(pm, ri),
                GridLayout.LayoutParams().apply {
                    width = dp(184)
                    height = dp(150)
                    setMargins(dp(10), dp(10), dp(10), dp(10))
                }
            )
        }
        if (g.childCount > 0 && (hadFocus || g.findFocus() == null)) {
            g.post { g.getChildAt(0)?.requestFocus() }
        }
    }

    private fun queryLaunchables(pm: PackageManager): List<ResolveInfo> {
        var list = pm.queryIntentActivities(
            Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LEANBACK_LAUNCHER), 0
        )
        if (list.isEmpty()) {
            list = pm.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
        }
        val me = packageName
        return list
            .filter { it.activityInfo.packageName != me }
            .distinctBy { it.activityInfo.packageName }
            .sortedBy { it.loadLabel(pm).toString().lowercase(Locale.getDefault()) }
    }

    private fun buildTile(pm: PackageManager, ri: ResolveInfo): View {
        val label = ri.loadLabel(pm).toString()
        // TV apps usually ship a banner (16:9). Fall back to the square icon.
        val art: Drawable? = ri.activityInfo.loadBanner(pm) ?: ri.loadIcon(pm)

        val img = ImageView(this).apply {
            setImageDrawable(art)
            scaleType = ImageView.ScaleType.FIT_CENTER
        }
        val txt = TextView(this).apply {
            text = label
            textSize = 14f
            setTextColor(0xFFFFFFFF.toInt())
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            gravity = Gravity.CENTER
        }

        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(12), dp(12), dp(12), dp(10))
            background = glass()
            isFocusable = true
            addView(img, LinearLayout.LayoutParams(dp(150), dp(84)))
            addView(
                txt,
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                    .apply { topMargin = dp(10) }
            )
            setOnFocusChangeListener { v, hasFocus ->
                val s = if (hasFocus) 1.08f else 1f
                v.animate().scaleX(s).scaleY(s).setDuration(150).start()
                v.elevation = if (hasFocus) dp(10).toFloat() else 0f
            }
            setOnClickListener { openApp(ri) }
        }
    }

    private fun openApp(ri: ResolveInfo) {
        val intent = Intent(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LEANBACK_LAUNCHER)
            .setClassName(ri.activityInfo.packageName, ri.activityInfo.name)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            startActivity(intent)
        } catch (e: Exception) {
            Toast.makeText(this, "Can't open ${ri.loadLabel(packageManager)}", Toast.LENGTH_SHORT).show()
        }
    }
}
