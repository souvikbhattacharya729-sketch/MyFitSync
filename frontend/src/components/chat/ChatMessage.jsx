import React from 'react';
import { User, Activity, CheckCircle2, Dumbbell, Utensils, Moon, AlertTriangle } from 'lucide-react';
import { ClarificationChips } from './ClarificationChips';

export const ChatMessage = ({ message, onSelectChip }) => {
  const isUser = message.sender === 'user' || message.role === 'user';
  const textContent = message.reply || message.text || message.content || '';

  if (isUser) {
    return (
      <div className="flex justify-end mb-3.5">
        <div className="flex max-w-[85%] items-end gap-2">
          <div className="rounded-2xl rounded-br-sm bg-[#6BA985] text-white px-4 py-2.5 text-sm font-medium shadow-sm break-words whitespace-pre-wrap">
            {textContent}
          </div>
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#DCEFE3] dark:bg-[#1E352B] text-[#263D32] dark:text-[#A8D5B5] border border-[#A8D5B5]/40 dark:border-[#2E4D40]">
            <User className="h-3.5 w-3.5" />
          </div>
        </div>
      </div>
    );
  }

  const saved = message.saved || {};
  const workouts = saved.workouts || [];
  const nutrition = saved.nutrition || [];
  const readiness = saved.readiness || [];
  const clarifications = message.clarifications || [];
  const warnings = message.warnings || [];
  const metrics = message.metrics || {};

  return (
    <div className="flex justify-start mb-3.5">
      <div className="flex max-w-[85%] items-start gap-2">
        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#6BA985] text-white shadow-sm mt-0.5">
          <Activity className="h-3.5 w-3.5" />
        </div>

        <div className="flex min-w-0 flex-col gap-2 rounded-2xl rounded-tl-sm border border-[#E5EDE7] dark:border-[#243830] bg-white dark:bg-[#16221D] p-3.5 text-sm text-[#263D32] dark:text-[#E7F0EA] shadow-sm break-words">
          <p className="leading-relaxed whitespace-pre-wrap break-words">{textContent}</p>

          {/* Warnings Banner */}
          {warnings.length > 0 && (
            <div className="rounded-xl border border-amber-200 dark:border-amber-800/60 bg-amber-50 dark:bg-amber-950/40 p-3 text-xs text-amber-800 dark:text-amber-200 flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" />
              <div className="space-y-0.5">
                {warnings.map((w, i) => (
                  <p key={i}>{w}</p>
                ))}
              </div>
            </div>
          )}

          {/* Structured Confirmation Cards for Saved Records */}
          {(workouts.length > 0 || nutrition.length > 0 || readiness.length > 0) && (
            <div className="mt-1 space-y-2 rounded-xl bg-[#F6FAF7] dark:bg-[#111C17] p-3 border border-[#E5EDE7] dark:border-[#243830]">
              <div className="flex items-center gap-1.5 text-xs font-bold text-[#6BA985]">
                <CheckCircle2 className="h-3.5 w-3.5" />
                <span>Saved to Verified Database:</span>
              </div>

              {workouts.map((w, idx) => (
                <div key={idx} className="flex items-center justify-between text-xs py-1 border-b border-[#E5EDE7] dark:border-[#243830] last:border-0 gap-2">
                  <div className="flex items-center gap-2">
                    <Dumbbell className="h-3.5 w-3.5 text-[#6BA985]" />
                    <span className="font-bold capitalize">{w.exercise.replace('_', ' ')}</span>
                  </div>
                  <div className="text-[#77847C] dark:text-[#9CB0A4]">
                    <span className="text-[#263D32] dark:text-[#E7F0EA] font-semibold">{w.weight_kg} kg</span> × {w.reps} reps × {w.sets} sets
                    {w.rpe ? <span className="ml-1 font-mono">(@RPE {w.rpe})</span> : null}
                  </div>
                </div>
              ))}

              {nutrition.map((n, idx) => (
                <div key={idx} className="flex items-center justify-between text-xs py-1 border-b border-[#E5EDE7] dark:border-[#243830] last:border-0 gap-2">
                  <div className="flex items-center gap-2">
                    <Utensils className="h-3.5 w-3.5" />
                    <span className="font-bold">{n.meal_title || 'Meal'}</span>
                  </div>
                  <div className="text-[#77847C] dark:text-[#9CB0A4]">
                    {n.calories ? <span className="text-[#6BA985] font-black">{n.calories} kcal</span> : null}
                    {n.protein_g ? <span className="ml-2 font-semibold">{n.protein_g}g P</span> : null}
                    {n.carbs_g ? <span className="ml-1.5">{n.carbs_g}g C</span> : null}
                    {n.fat_g ? <span className="ml-1.5">{n.fat_g}g F</span> : null}
                  </div>
                </div>
              ))}

              {readiness.map((r, idx) => (
                <div key={idx} className="flex items-center justify-between text-xs py-1 gap-2">
                  <div className="flex items-center gap-2">
                    <Moon className="h-3.5 w-3.5 text-[#6BA985]" />
                    <span className="font-bold">Recovery Status</span>
                  </div>
                  <div className="text-[#77847C] dark:text-[#9CB0A4]">
                    {r.sleep_hours ? <span className="font-medium">{r.sleep_hours}h sleep</span> : null}
                    {r.soreness_score ? <span className="ml-2 font-medium">Soreness {r.soreness_score}/10</span> : null}
                    {r.resting_hr ? <span className="ml-2 font-medium">{r.resting_hr} bpm</span> : null}
                  </div>
                </div>
              ))}
            </div>
          )}

          {metrics.session_volume_kg > 0 && (
            <div className="flex items-center gap-3 text-[11px] font-semibold text-[#77847C] dark:text-[#9CB0A4] pt-1">
              <span>
                Session Volume: <strong className="text-[#263D32] dark:text-[#E7F0EA]">{metrics.session_volume_kg} kg</strong>
              </span>
              {Object.keys(metrics.best_e1rm || {}).length > 0 && (
                <span>
                  Est. 1RM:{' '}
                  {Object.entries(metrics.best_e1rm).map(([ex, val]) => (
                    <strong key={ex} className="text-[#6BA985] ml-1">
                      {ex.replace('_', ' ')}: {val} kg
                    </strong>
                  ))}
                </span>
              )}
            </div>
          )}

          {clarifications.length > 0 && (
            <ClarificationChips clarifications={clarifications} onSelect={onSelectChip} />
          )}
        </div>
      </div>
    </div>
  );
};
