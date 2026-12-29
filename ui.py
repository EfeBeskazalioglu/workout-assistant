import gradio as gr
import pandas as pd
from pydantic import ValidationError
from instructor.core import InstructorRetryException
from openai import OpenAIError
from rate_limit import RateLimitError
from exercises import UnknownExerciseError

HISTORY_COLUMNS = ["tarih", "egzersiz", "set", "rep", "ağırlık", "birim", "rpe"]
NO_EXERCISE_MSG = "Metinde egzersiz bulunamadı, örn. '3x8 60kg squat'"
BUSY_MSG = "Servis şu an yoğun ya da günlük ücretsiz kota doldu, daha sonra tekrar dene"
LIMIT_MSG = "Demo şu an yoğun, daha sonra tekrar dene"
MAX_MESSAGE_LENGTH = 1000  # room for a whole program
WELCOME = "Yaptığın antrenmanı yaz, geçmişinle karşılaştırayım. Gelişimini de sorabilirsin."
EXAMPLES = ["3x8 bench press 55kg", "Squat'ım son bir ayda arttı mı?", "3x8 overhead press 32.5kg", "Bugün 4x15 mekik çektim",
            "Programım: A günü squat 3x8, bench press 3x8. B günü deadlift 3x5, barfiks 3x6.", "Sırada ne var?"]
DEMO_NOTE = "Bu herkese açık bir demo: yazdığın metin gerçekten işlenir ama kaydedilmez. Tablodaki antrenmanlar örnektir."


def unknown_exercise_msg(error: UnknownExerciseError) -> str:
    hint = f" Şunu mu demek istedin: {', '.join(error.suggestions)}?" if error.suggestions else ""
    return f"'{error.name}' egzersiz listesinde yok, kaydedilmedi.{hint}"


def build_ui(submit_workout, list_workouts, coach_reply, demo_mode=False):
    """Gradio UI. Calls the same functions as the API endpoints (no HTTP)."""

    def history():
        workouts = sorted(list_workouts(), key=lambda w: (w.workout_date, w.id), reverse=True)
        rows = [
            [w.workout_date.isoformat(), e.exercise, e.sets, e.reps, e.weight, e.unit, e.rpe]
            for w in workouts
            for e in w.exercises
        ]
        # dtype=object keeps missing values as None instead of NaN in the table
        return pd.DataFrame(rows, columns=HISTORY_COLUMNS, dtype=object)

    def save(text):
        if not text or not text.strip():
            raise gr.Error(NO_EXERCISE_MSG)
        try:
            workout = submit_workout(text)
        except ValidationError:
            raise gr.Error(NO_EXERCISE_MSG)
        except InstructorRetryException:
            raise gr.Error(BUSY_MSG)
        except UnknownExerciseError as e:
            raise gr.Error(unknown_exercise_msg(e))
        except RateLimitError:
            raise gr.Error(LIMIT_MSG)
        return workout.model_dump(mode="json"), history()

    def chat(message, messages, session):
        """messages is the visitor's own chat, kept in their browser session only."""
        if not message or not message.strip():
            return "", messages, messages, session, gr.skip()
        try:
            answer = coach_reply(message, messages, session)
        except (InstructorRetryException, OpenAIError):
            raise gr.Error(BUSY_MSG)
        except RateLimitError:
            raise gr.Error(LIMIT_MSG)
        messages = messages + [{"role": "user", "content": message}, {"role": "assistant", "content": answer}]
        return "", messages, messages, session, history()

    with gr.Blocks(title="Workout Assistant") as demo:
        if demo_mode:
            gr.Markdown(DEMO_NOTE)
        with gr.Tab("Koç"):
            messages = gr.State([])
            session = gr.State({})
            chatbot = gr.Chatbot(label="Koç", placeholder=WELCOME, height=420, buttons=["copy"])
            message = gr.Textbox(label="Mesajın", placeholder=EXAMPLES[0], max_length=MAX_MESSAGE_LENGTH)
            send_btn = gr.Button("Gönder", variant="primary")
            gr.Examples(EXAMPLES, inputs=message, label="Örnekler")
        with gr.Tab("Yapılandırılmış kayıt"):
            text = gr.Textbox(label="Antrenman", placeholder="3x8 60kg squat, 3x10 bench 50kg", lines=3)
            save_btn = gr.Button("Dene" if demo_mode else "Kaydet", variant="primary")
            saved = gr.JSON(label="Sonuç" if demo_mode else "Kaydedilen")
        table = gr.Dataframe(headers=HISTORY_COLUMNS, label="Geçmiş", interactive=False)

        gr.on(
            [send_btn.click, message.submit], chat,
            inputs=[message, messages, session], outputs=[message, messages, chatbot, session, table], concurrency_limit=1,
        )
        chatbot.clear(lambda: ([], {}), outputs=[messages, session])  # the coach forgets the chat too
        save_btn.click(save, inputs=text, outputs=[saved, table])
        demo.load(history, outputs=table)

    return demo
