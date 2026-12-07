import gradio as gr
import pandas as pd
from pydantic import ValidationError
from instructor.core import InstructorRetryException

HISTORY_COLUMNS = ["tarih", "egzersiz", "set", "rep", "ağırlık", "birim", "rpe"]
NO_EXERCISE_MSG = "Metinde egzersiz bulunamadı, örn. '3x8 60kg squat'"
BUSY_MSG = "Servis şu an yoğun, birkaç saniye sonra tekrar dene"


def build_ui(create_workout, list_workouts):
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
            workout = create_workout(text)
        except ValidationError:
            raise gr.Error(NO_EXERCISE_MSG)
        except InstructorRetryException:
            raise gr.Error(BUSY_MSG)
        return workout.model_dump(mode="json"), history()

    with gr.Blocks(title="Workout Assistant") as demo:
        text = gr.Textbox(label="Antrenman", placeholder="3x8 60kg squat, 3x10 bench 50kg", lines=3)
        save_btn = gr.Button("Kaydet", variant="primary")
        saved = gr.JSON(label="Kaydedilen")
        table = gr.Dataframe(headers=HISTORY_COLUMNS, label="Geçmiş", interactive=False)

        save_btn.click(save, inputs=text, outputs=[saved, table])
        demo.load(history, outputs=table)

    return demo
