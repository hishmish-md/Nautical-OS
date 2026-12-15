# Five things to try in Nautical Assistant

Open **Nautical Assistant** on the installed desktop. Use the default mode with **Settings → Assistant → Chat only** off. Send each prompt separately on the **Assistant** page.

## 1. Ask a question with the model stopped

The built-in guides work offline with **Settings → Privacy → Use indexed documentation** enabled.

> Why keep Cargo.lock in version control?

The guide explains how teammates and automated builds can use the same dependency versions. Next, try a live reading.

> How much RAM is available right now?

Look for available RAM in MiB. Swap readings appear on a separate line when available.

## 2. Investigate a printing problem

Choose **Diagnostics → Quick overview**. Leave **Save report locally** unchecked to preserve your last report, then select **Run check**. Look for failed services. **Unavailable** means the check lacked evidence.

> Is cups.service active?

If the printing service failed, ask about the failure.

> Why did cups.service fail?

Nautical summarizes patterns from up to 24 accessible journal lines from this boot. The cause can remain unknown.

## 3. Draft a project description

Open **Switch project** and create a fresh project called `tide-demo`. Under **Models**, select an installed Light or Full profile. Choose **Check launch**, then **Start model**. Wait for **Running**.

> Draft a one-sentence project description for Tide, a Rust tool that summarizes local weather data.

This draft uses the brief and your writing preferences. Include all essential facts in the prompt. Check for invented features before using the text.

## 4. Try a reversible project note

This exercise needs **Settings → Privacy → Use saved memory** enabled. In **Memory → This project**, paste the sentence you reviewed. Choose **7 days** and select **Save note** if you approve the wording.

> What do you remember about this project?

Switch to a second fresh project and repeat the question. The Tide note should stay in `tide-demo`. Return there and select **Remove note → Remove** on the test note to undo the addition. Saved chat history is separate. Keep secrets out of both.

## 5. Practice reviewing a system change

Try this only if `cups.service` is active.

> Please restart cups.service

Check the target in the preview. Choose **Dismiss** to finish the exercise without interrupting printing. If no executable preview appears, stop here.

For an intentional restart, wait until printing finishes. Review a fresh preview and select **Review and approve → Approve** within five minutes. The desktop may ask you to authenticate. Chat replies cannot authorize changes. A restart has no automatic undo. If verification fails, check service status before retrying.
