package cz.petermikula.mojevidea

import android.os.Bundle
import android.text.InputType
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import androidx.leanback.app.GuidedStepSupportFragment
import androidx.leanback.widget.GuidanceStylist
import androidx.leanback.widget.GuidedAction
import org.json.JSONObject

class SettingsActivity : FragmentActivity() {
    /** Podržené Zpět: rovnou do hlavní nabídky (viz [Home]). */
    override fun dispatchKeyEvent(event: android.view.KeyEvent): Boolean =
        Home.dispatch(this, event) || super.dispatchKeyEvent(event)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) {
            GuidedStepSupportFragment.addAsRoot(this, SettingsFragment(), android.R.id.content)
        }
    }
}

/** Přihlášení k Přehraj.to, klíč TMDB a spuštění synchronizace. */
class SettingsFragment : GuidedStepSupportFragment() {
    private companion object {
        const val EMAIL = 1L
        const val PASSWORD = 2L
        const val TMDB = 3L
        const val SAVE = 4L
        const val SYNC = 5L
        const val BACK = 6L
        const val STORAGE = 7L
        const val UPDATE = 8L
        const val CLEANUP = 11L
        const val OS_KEY = 12L
        const val OS_USER = 13L
        const val OS_PASSWORD = 14L
        const val AHEAD = 15L
    }

    override fun onCreateGuidance(savedInstanceState: Bundle?): GuidanceStylist.Guidance {
        return GuidanceStylist.Guidance(
            "Nastavení",
            "Vyplňte e-mail a heslo k Přehraj.to a zvolte Uložit a ověřit. Klíč TMDB je nepovinný – " +
                "doplní plakáty a hodnocení, když ČSFD neodpovídá. iVysílání přihlášení nepotřebuje.",
            getString(R.string.app_name),
            ContextCompat.getDrawable(requireContext(), R.mipmap.ic_launcher),
        )
    }

    override fun onCreateActions(actions: MutableList<GuidedAction>, savedInstanceState: Bundle?) {
        val context = requireContext()
        actions.add(
            GuidedAction.Builder(context).id(EMAIL).title("E-mail").description("")
                .descriptionEditable(true)
                .descriptionEditInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS)
                .build()
        )
        actions.add(
            GuidedAction.Builder(context).id(PASSWORD).title("Heslo").description("")
                .descriptionEditable(true)
                .descriptionEditInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
                .descriptionInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
                .build()
        )
        actions.add(
            GuidedAction.Builder(context).id(TMDB).title("Klíč TMDB (nepovinný)").description("")
                .descriptionEditable(true)
                .descriptionEditInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
                .build()
        )
        // titulky z OpenSubtitles.com: klíč k rozhraní (zdarma po registraci), jméno a heslo zvýší denní počet stažení
        actions.add(
            GuidedAction.Builder(context).id(OS_KEY).title("Klíč OpenSubtitles (pro hledání titulků)").description("")
                .descriptionEditable(true)
                .descriptionEditInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
                .build()
        )
        actions.add(
            GuidedAction.Builder(context).id(OS_USER).title("Jméno na OpenSubtitles").description("")
                .descriptionEditable(true)
                .descriptionEditInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
                .build()
        )
        actions.add(
            GuidedAction.Builder(context).id(OS_PASSWORD).title("Heslo na OpenSubtitles").description("")
                .descriptionEditable(true)
                .descriptionEditInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
                .descriptionInputType(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
                .build()
        )
        actions.add(GuidedAction.Builder(context).id(SAVE).title("Uložit a ověřit přihlášení").build())
        actions.add(
            GuidedAction.Builder(context).id(SYNC).title("Synchronizovat s účtem")
                .description("Načte nahraná videa a doplní metadata").build()
        )
        // Jazyk a kvalita přehrávání tu nejsou: mají vlastní dlaždici v Nástrojích (i s nejnižší kvalitou).
        actions.add(
            GuidedAction.Builder(context).id(STORAGE).title("Úložiště pro stahování")
                .description("Zjišťuji…").build()
        )
        actions.add(
            GuidedAction.Builder(context).id(CLEANUP).title("Mazat stažené po dokoukání").description("").build()
        )
        // seriál sledovaný ze stažených souborů: další díl (nebo dva) se stáhne sám, dokoukaný se smaže
        actions.add(
            GuidedAction.Builder(context).id(AHEAD).title("Stahovat další díly seriálu dopředu").description("").build()
        )
        actions.add(
            GuidedAction.Builder(context).id(UPDATE).title("Zkontrolovat aktualizace")
                .description("Verze ${Updater.currentVersion(context)}").build()
        )
        actions.add(GuidedAction.Builder(context).id(BACK).title("Zpět").build())
    }

    private var downloadDir = ""
    private var choices = JSONObject()
    private var cleanup = false
    private var ahead = 0            // kolik dalších dílů se stahuje dopředu (0 = vypnuto)
    private var aheadChoices = 3     // 0, 1, 2

    private fun showCleanup() {
        setText(CLEANUP, if (cleanup) "Zapnuto – dokoukaný soubor se z disku smaže" else "Vypnuto")
    }

    /** Popis zvoleného úložiště; bez volby se použije první připojený USB disk. */
    private fun showStorage() {
        val volume = Storage.target(requireContext(), downloadDir)
        setText(STORAGE, volume?.description ?: "USB disk není připojený")
    }

    private fun chooseStorage() {
        val context = requireContext()
        val volumes = Storage.volumes(context)
        if (volumes.isEmpty()) {
            Toast.makeText(context, "Žádné úložiště není dostupné.", Toast.LENGTH_LONG).show()
            return
        }
        android.app.AlertDialog.Builder(context)
            .setTitle(if (volumes.any { it.removable }) "Kam stahovat" else "Kam stahovat (USB disk není připojený)")
            .setAdapter(Dialogs.items(context, volumes.map { it.description })) { _, which ->
                downloadDir = volumes[which].dir.absolutePath
                Api.call("settings_set", JSONObject().put("download_dir", downloadDir)) {
                    if (!isAdded) return@call
                    showStorage()
                    DownloadService.start(requireContext())  // co čekalo na disk, může začít
                }
            }
            .showStyled()
    }

    override fun onViewCreated(view: android.view.View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        Api.call("settings_get") { result ->
            val data = result.data
            if (!isAdded || data == null) return@call
            setText(EMAIL, data.optString("username"))
            setText(TMDB, data.optString("tmdb_key"))
            setText(OS_KEY, data.optString("os_key"))
            setText(OS_USER, data.optString("os_user"))
            if (data.optBoolean("has_os_password")) {
                findActionById(OS_PASSWORD)?.title = "Heslo na OpenSubtitles (uložené)"
                notifyActionChanged(findActionPositionById(OS_PASSWORD))
            }
            downloadDir = data.optString("download_dir")
            showStorage()
            choices = data
            cleanup = data.optBoolean("delete_watched")
            showCleanup()
            ahead = data.optInt("download_ahead")
            setText(AHEAD, data.optString("download_ahead_text"))
            if (data.optBoolean("has_password")) {
                findActionById(PASSWORD)?.title = "Heslo (uložené – vyplňte jen při změně)"
                notifyActionChanged(findActionPositionById(PASSWORD))
            }
        }
    }

    private fun setText(id: Long, value: String) {
        val action = findActionById(id) ?: return
        // Jen description: Leanback zapisuje upravený text do editDescription, pokud je nastavené,
        // a hodnota čtená z description by pak zůstala stará.
        action.description = value
        notifyActionChanged(findActionPositionById(id))
    }

    private fun text(id: Long): String = findActionById(id)?.description?.toString()?.trim().orEmpty()

    private fun save(done: () -> Unit) {
        val params = JSONObject().put("username", text(EMAIL)).put("tmdb_key", text(TMDB))
            .put("os_key", text(OS_KEY)).put("os_user", text(OS_USER))
        val password = text(PASSWORD)
        if (password.isNotEmpty()) params.put("password", password)
        val osPassword = text(OS_PASSWORD)
        if (osPassword.isNotEmpty()) params.put("os_password", osPassword)
        Api.call("settings_set", params) { result ->
            if (!isAdded) return@call
            if (result.ok) done() else Toast.makeText(requireContext(), result.error, Toast.LENGTH_LONG).show()
        }
    }

    override fun onGuidedActionClicked(action: GuidedAction) {
        val activity = requireActivity()
        when (action.id) {
            SAVE -> save {
                Navigator.runCommand(activity, "Ověření přihlášení", Target("command", "account_status", JSONObject(), "")) {}
            }
            SYNC -> save {
                Navigator.runCommand(activity, "Synchronizace", Target("command", "sync", JSONObject(), "")) {}
            }
            STORAGE -> chooseStorage()
            CLEANUP -> Api.call("settings_set", JSONObject().put("delete_watched", !cleanup)) { result ->
                val data = result.data
                if (!isAdded || data == null) return@call
                cleanup = data.optBoolean("delete_watched")
                showCleanup()
            }
            AHEAD -> Api.call("settings_set", JSONObject().put("download_ahead", (ahead + 1) % aheadChoices)) { result ->
                val data = result.data
                if (!isAdded || data == null) return@call
                ahead = data.optInt("download_ahead")
                setText(AHEAD, data.optString("download_ahead_text"))
            }
            UPDATE -> Updater.check(activity, force = true)
            BACK -> activity.finish()
        }
    }
}
