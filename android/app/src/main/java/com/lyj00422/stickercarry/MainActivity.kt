package com.lyj00422.stickercarry

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.database.Cursor
import android.graphics.BitmapFactory
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.FrameLayout
import android.widget.GridLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import androidx.core.content.FileProvider
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlin.math.max

/**
 * Android implementation of the portable part of StickerCarry.
 *
 * The local library is deliberately kept behind small operations here so the
 * future Rust/HTTP backend can replace import and share without changing the
 * screen. Android platform integrations use the public SAF and share intents.
 */
class MainActivity : Activity() {
    private data class Sticker(val id: String, val name: String, val file: File)

    private val stickers = linkedMapOf<String, Sticker>()
    private val selected = linkedSetOf<String>()
    private lateinit var grid: GridLayout
    private lateinit var selectionLabel: TextView
    private lateinit var statusLabel: TextView
    private lateinit var shareButton: TextView
    private lateinit var totalLabel: TextView
    private lateinit var selectedStatLabel: TextView
    private lateinit var targetSpinner: Spinner
    private val prefs by lazy { getSharedPreferences("library", MODE_PRIVATE) }
    private val stickerDirectory by lazy { File(filesDir, "stickers") }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = getColor(R.color.sc_background)
        window.navigationBarColor = getColor(R.color.sc_background)
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
        stickerDirectory.mkdirs()
        loadLibrary()
        setContentView(buildContent())
        renderGrid()
        handleIncomingIntent(intent)
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_PICK || resultCode != RESULT_OK || data == null) return
        val uris = buildList {
            data.data?.let(::add)
            data.clipData?.let { clip ->
                for (index in 0 until clip.itemCount) add(clip.getItemAt(index).uri)
            }
        }.distinct()
        importUris(uris)
    }

    private fun buildContent(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(getColor(R.color.sc_background))
        }
        val scroll = ScrollView(this).apply { isFillViewport = true }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(18), dp(20), dp(28))
        }
        scroll.addView(content)
        root.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))

        content.addView(buildHeader())
        content.addView(buildHeroCard().withMargins(0, 22, 0, 18))
        content.addView(buildStatsRow())
        content.addView(sectionTitle("我的素材", "长按图片可删除").withMargins(0, 24, 0, 10))

        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val importButton = actionButton("＋  添加图片", true).apply { setOnClickListener { chooseImages() } }
        actions.addView(importButton, LinearLayout.LayoutParams(0, dp(50), 1f))
        val selectAll = actionButton("全选", false).apply {
            setOnClickListener {
                if (stickers.isNotEmpty() && selected.size == stickers.size) selected.clear()
                else selected.addAll(stickers.keys)
                renderGrid()
            }
        }
        actions.addView(selectAll, LinearLayout.LayoutParams(dp(84), dp(50)).apply { setMargins(dp(10), 0, 0, 0) })
        content.addView(actions)
        content.addView(text("支持 PNG、JPG、WEBP，可一次选择多张图片", 12, false, R.color.sc_muted).withMargins(4, 7, 0, 0))

        val shareCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(13), dp(14), dp(14))
            background = rounded(R.color.sc_card, 18)
        }.withMargins(0, 22, 0, 12)
        shareCard.addView(text("发送到哪里？", 13, true, R.color.sc_text))
        val shareRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }.withMargins(0, 8, 0, 0)
        targetSpinner = Spinner(this).apply {
            background = rounded(R.color.sc_field, 12, R.color.sc_border, 1)
            setPadding(dp(10), 0, dp(8), 0)
            adapter = ArrayAdapter(this@MainActivity, android.R.layout.simple_spinner_dropdown_item, TARGET_LABELS)
        }
        shareRow.addView(targetSpinner, LinearLayout.LayoutParams(0, dp(50), 1f))
        shareButton = actionButton("分享选中", true).apply {
            isEnabled = false
            alpha = .48f
            setOnClickListener { shareSelected() }
        }
        shareRow.addView(shareButton, LinearLayout.LayoutParams(dp(126), dp(50)).apply { setMargins(dp(10), 0, 0, 0) })
        shareCard.addView(shareRow)
        content.addView(shareCard)

        selectionLabel = text("还没有选择图片", 13, false, R.color.sc_muted)
        content.addView(selectionLabel.withMargins(4, 0, 0, 2))
        statusLabel = text("", 13, false, R.color.sc_primary)
        content.addView(statusLabel.withMargins(4, 4, 0, 8))

        grid = GridLayout(this).apply {
            columnCount = 3
            alignmentMode = GridLayout.ALIGN_BOUNDS
            useDefaultMargins = false
        }
        content.addView(grid, LinearLayout.LayoutParams(-1, -2))
        return root
    }

    private fun buildHeader(): View {
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val mark = TextView(this).apply {
            text = "✦"
            textSize = 21f
            gravity = Gravity.CENTER
            setTextColor(getColor(R.color.sc_white))
            background = rounded(R.color.sc_primary, 16)
        }
        row.addView(mark, LinearLayout.LayoutParams(dp(44), dp(44)))
        val titles = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(12), 0, 0, 0) }
        titles.addView(text("表情随行", 22, true, R.color.sc_text))
        titles.addView(text("把喜欢的表情带到每个聊天窗口", 12, false, R.color.sc_muted).withMargins(0, 2, 0, 0))
        row.addView(titles, LinearLayout.LayoutParams(0, -2, 1f))
        val local = text("本地", 11, true, R.color.sc_primary).apply {
            gravity = Gravity.CENTER
            setPadding(dp(10), dp(6), dp(10), dp(6))
            background = rounded(R.color.sc_primary_soft, 20)
        }
        row.addView(local)
        return row
    }

    private fun buildHeroCard(): View {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(18), dp(18), dp(18))
            background = rounded(R.color.sc_hero, 22)
        }
        card.addView(text("今天也要发送一点可爱", 20, true, R.color.sc_white))
        card.addView(text("整理本地素材，选中后交给微信、QQ、Telegram 或小红书。", 13, false, R.color.sc_hero_text).withMargins(0, 6, 0, 0))
        val note = text("系统分享 · 安全传递 · 不上传图片", 11, true, R.color.sc_white).apply {
            setPadding(dp(10), dp(7), dp(10), dp(7))
            background = rounded(R.color.sc_hero_badge, 12)
        }
        card.addView(note.withMargins(0, 14, 0, 0))
        return card
    }

    private fun buildStatsRow(): View {
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val total = statCard("素材总数", "0")
        totalLabel = total.second
        val chosen = statCard("已选择", "0")
        selectedStatLabel = chosen.second
        row.addView(total.first, LinearLayout.LayoutParams(0, dp(78), 1f))
        row.addView(chosen.first, LinearLayout.LayoutParams(0, dp(78), 1f).apply { setMargins(dp(10), 0, 0, 0) })
        val ready = statCard("分享方式", "系统")
        row.addView(ready.first, LinearLayout.LayoutParams(0, dp(78), 1f).apply { setMargins(dp(10), 0, 0, 0) })
        return row
    }

    private fun statCard(title: String, value: String): Pair<View, TextView> {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(13), dp(10), dp(10), dp(9))
            background = rounded(R.color.sc_card, 16, R.color.sc_border, 1)
        }
        card.addView(text(title, 11, false, R.color.sc_muted))
        val valueView = text(value, 18, true, R.color.sc_text).withMargins(0, 3, 0, 0)
        card.addView(valueView)
        return card to valueView
    }

    private fun sectionTitle(title: String, action: String): View {
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        row.addView(text(title, 18, true, R.color.sc_text), LinearLayout.LayoutParams(0, -2, 1f))
        row.addView(text(action, 11, false, R.color.sc_muted))
        return row
    }

    private fun actionButton(label: String, primary: Boolean): TextView = TextView(this).apply {
        text = label
        textSize = 14f
        gravity = Gravity.CENTER
        setTypeface(typeface, Typeface.BOLD)
        setTextColor(getColor(if (primary) R.color.sc_white else R.color.sc_text))
        background = rounded(if (primary) R.color.sc_primary else R.color.sc_card, 15, if (primary) null else R.color.sc_border, if (primary) 0 else 1)
        stateListAnimator = null
    }

    private fun chooseImages() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "image/*"
            putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        }
        startActivityForResult(intent, REQUEST_PICK)
    }

    private fun importUris(uris: List<Uri>) {
        if (uris.isEmpty()) return
        statusLabel.text = "正在导入 ${uris.size} 张图片…"
        Thread {
            val imported = mutableListOf<Sticker>()
            uris.forEach { uri ->
                try { copyUri(uri)?.let(imported::add) } catch (_: IOException) { }
            }
            runOnUiThread {
                imported.forEach { stickers[it.id] = it }
                saveLibrary()
                renderGrid()
                statusLabel.text = if (imported.isEmpty()) "没有可读取的图片" else "已添加 ${imported.size} 张图片"
            }
        }.start()
    }

    private fun copyUri(uri: Uri): Sticker? {
        val name = queryDisplayName(uri) ?: "表情-${UUID.randomUUID()}"
        val id = UUID.randomUUID().toString()
        val file = File(stickerDirectory, "$id.${extensionFor(uri, name)}")
        val input = contentResolver.openInputStream(uri) ?: return null
        input.use { source -> file.outputStream().use { target -> source.copyTo(target) } }
        return Sticker(id, name, file)
    }

    private fun handleIncomingIntent(incoming: Intent?) {
        if (incoming == null) return
        if (incoming.action != Intent.ACTION_SEND && incoming.action != Intent.ACTION_SEND_MULTIPLE) return
        val uris = buildList {
            incoming.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)?.let(::add)
            incoming.clipData?.let { clip ->
                for (index in 0 until clip.itemCount) add(clip.getItemAt(index).uri)
            }
        }.distinct()
        importUris(uris)
    }

    private fun renderGrid() {
        if (!::grid.isInitialized) return
        grid.removeAllViews()
        val tileWidth = max(dp(94), (resources.displayMetrics.widthPixels - dp(68)) / 3)
        stickers.values.forEach { sticker ->
            val isSelected = selected.contains(sticker.id)
            val tile = FrameLayout(this).apply {
                setPadding(dp(5), dp(5), dp(5), dp(5))
                background = rounded(if (isSelected) R.color.sc_selected else R.color.sc_card, 16, if (isSelected) R.color.sc_primary else R.color.sc_border, if (isSelected) 2 else 1)
                elevation = dp(2).toFloat()
                contentDescription = if (isSelected) "已选择 ${sticker.name}" else sticker.name
                setOnClickListener { toggleSelection(sticker.id) }
                setOnLongClickListener { confirmDelete(sticker); true }
            }
            val image = ImageView(this).apply {
                layoutParams = FrameLayout.LayoutParams(-1, dp(92)).apply { gravity = Gravity.CENTER }
                scaleType = ImageView.ScaleType.CENTER_INSIDE
                setPadding(dp(8), dp(8), dp(8), dp(8))
                background = rounded(R.color.sc_image_background, 12)
                setImageBitmap(BitmapFactory.decodeFile(sticker.file.absolutePath))
                contentDescription = sticker.name
            }
            tile.addView(image)
            if (isSelected) {
                val badge = text("✓", 13, true, R.color.sc_white).apply {
                    gravity = Gravity.CENTER
                    background = rounded(R.color.sc_primary, 12)
                }
                tile.addView(badge, FrameLayout.LayoutParams(dp(26), dp(26), Gravity.TOP or Gravity.END))
            }
            grid.addView(tile, GridLayout.LayoutParams().apply {
                width = tileWidth
                height = dp(108)
                setMargins(dp(4), dp(4), dp(4), dp(4))
            })
        }
        updateSelection()
    }

    private fun toggleSelection(id: String) {
        if (!selected.add(id)) selected.remove(id)
        renderGrid()
    }

    private fun updateSelection() {
        if (!::selectionLabel.isInitialized) return
        val count = selected.size
        selectionLabel.text = if (count == 0) "还没有选择图片" else "已选择 $count 张图片，点击分享即可发送"
        selectedStatLabel.text = count.toString()
        totalLabel.text = stickers.size.toString()
        shareButton.isEnabled = count > 0
        shareButton.alpha = if (count > 0) 1f else .48f
    }

    private fun shareSelected() {
        val files = stickers.values.filter { selected.contains(it.id) && it.file.isFile }
        if (files.isEmpty()) return
        val uris = files.map { FileProvider.getUriForFile(this, getString(R.string.file_provider_authority), it.file) }
        val intent = Intent(Intent.ACTION_SEND_MULTIPLE).apply {
            type = "image/*"
            putParcelableArrayListExtra(Intent.EXTRA_STREAM, ArrayList(uris))
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            clipData = android.content.ClipData.newUri(contentResolver, files.first().name, uris.first())
        }
        try {
            startActivity(Intent.createChooser(intent, "发送到 ${TARGET_LABELS[targetSpinner.selectedItemPosition]}"))
            statusLabel.text = "已打开系统分享面板"
        } catch (_: ActivityNotFoundException) {
            statusLabel.text = "系统中没有可接收图片的应用"
        }
    }

    private fun confirmDelete(sticker: Sticker) {
        android.app.AlertDialog.Builder(this)
            .setTitle("删除这张图片？")
            .setMessage(sticker.name)
            .setNegativeButton("取消", null)
            .setPositiveButton("删除") { _, _ ->
                selected.remove(sticker.id)
                stickers.remove(sticker.id)
                sticker.file.delete()
                saveLibrary()
                renderGrid()
                statusLabel.text = "已删除 1 张图片"
            }
            .show()
    }

    private fun loadLibrary() {
        val data = try { JSONArray(prefs.getString(KEY_ITEMS, "[]")) } catch (_: Exception) { JSONArray() }
        for (index in 0 until data.length()) {
            val item = data.optJSONObject(index) ?: continue
            val file = File(item.optString("path"))
            if (file.isFile) {
                val id = item.optString("id")
                stickers[id] = Sticker(id, item.optString("name", id), file)
            }
        }
    }

    private fun saveLibrary() {
        val data = JSONArray()
        stickers.values.forEach { sticker ->
            data.put(JSONObject().apply {
                put("id", sticker.id)
                put("name", sticker.name)
                put("path", sticker.file.absolutePath)
            })
        }
        prefs.edit().putString(KEY_ITEMS, data.toString()).apply()
    }

    private fun queryDisplayName(uri: Uri): String? {
        val cursor: Cursor? = contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
        cursor.use { result ->
            if (result != null && result.moveToFirst()) return result.getString(0)
        }
        return uri.lastPathSegment?.substringAfterLast('/')
    }

    private fun extensionFor(uri: Uri, name: String): String {
        val fromName = name.substringAfterLast('.', "").lowercase()
        if (fromName.matches(Regex("[a-z0-9]{2,5}"))) return fromName
        return when (contentResolver.getType(uri)) {
            "image/png" -> "png"
            "image/webp" -> "webp"
            "image/gif" -> "gif"
            else -> "jpg"
        }
    }

    private fun text(value: String, size: Int, bold: Boolean, color: Int): TextView = TextView(this).apply {
        text = value
        textSize = size.toFloat()
        setTextColor(getColor(color))
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }

    private fun rounded(color: Int, radius: Int, strokeColor: Int? = null, strokeWidth: Int = 0): GradientDrawable = GradientDrawable().apply {
        setColor(getColor(color))
        cornerRadius = dp(radius).toFloat()
        if (strokeColor != null && strokeWidth > 0) setStroke(dp(strokeWidth), getColor(strokeColor))
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun <T : View> T.withMargins(left: Int, top: Int, right: Int, bottom: Int): T {
        layoutParams = (layoutParams as? ViewGroup.MarginLayoutParams
            ?: ViewGroup.MarginLayoutParams(-1, -2)).also {
            it.setMargins(dp(left), dp(top), dp(right), dp(bottom))
        }
        return this
    }

    companion object {
        private const val REQUEST_PICK = 1001
        private const val KEY_ITEMS = "items"
        private val TARGET_LABELS = arrayOf("微信", "QQ", "Telegram", "小红书", "其他应用")
    }
}
