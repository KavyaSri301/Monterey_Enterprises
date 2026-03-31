import datetime
from datetime import timedelta

def is_weekend(date_str):
    """
    Returns True if date_str is Saturday or Sunday.
    Accepts 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS'.
    """
    if ' ' in date_str:
        date_part = date_str.split(' ')[0]
    else:
        date_part = date_str
    dt = datetime.datetime.strptime(date_part, "%Y-%m-%d")
    return dt.weekday() >= 5  

def load_transition_adjustment(today_is_weekend, next_is_weekend, temp_diff, outage_ratio):
    """
    Returns a fractional multiplier to adjust next day load.

    Parameters:
    - today_is_weekend: bool, is today's day weekend
    - next_is_weekend: bool, is the next day weekend
    - temp_diff: float, difference of average temperature today from 65°F (positive means hotter)
    - outage_ratio: float, outages relative to forecast load today

    Returns:
    - float multiplier (e.g., 1.05 means +5% load increase)
    """

    if today_is_weekend and next_is_weekend:
        base_adj = -0.01 
    elif not today_is_weekend and not next_is_weekend:
        base_adj = 0.03   
    elif today_is_weekend and not next_is_weekend:
        base_adj = +0.12  
    else:
        base_adj = -0.05 

    if temp_diff > 0:
        temp_adj = 0.007 * temp_diff
    else:
        temp_adj = 0.005 * temp_diff  

    outage_adj = -0.05 * min(outage_ratio, 0.1)  
    total_adj = base_adj + temp_adj + outage_adj
    multiplier = 1.0 + total_adj
    multiplier = max(min(multiplier, 1.15), 0.85)
    print(f"Load transition adj: base {base_adj:.3f}, temp {temp_adj:.3f}, outage {outage_adj:.3f} => multiplier {multiplier:.3f}")

    return multiplier



def calendar_transition_adjustment(today_is_weekend, next_is_weekend, load_delta_pct):
    print(load_delta_pct)
    if today_is_weekend and next_is_weekend:
        base_adj = -0.20
        mod_adj = 0.03 * load_delta_pct
        adj = base_adj + mod_adj
    elif not today_is_weekend and not next_is_weekend:
        base_adj = 0.0
        mod_adj = max(min(0.03 * load_delta_pct, 0.03), -0.03)
        adj = base_adj + mod_adj
        adj=-0.1
    elif today_is_weekend and not next_is_weekend:
        base_adj = 0.35
        mod_adj = 0.05 * load_delta_pct
        raw_adj = base_adj + mod_adj
        adj = max(raw_adj, 0.25)  
        adj = min(adj, 0.40)  
    else:
        base_adj = -0.20
        mod_adj = 0.05 * load_delta_pct
        adj = base_adj + mod_adj

    adj = max(min(adj, 0.3), -0.3)
    return adj




def estimate_next_day_load(today_inputs, is_next_day_weekend):
    L_today = today_inputs['forecast_load_mw']
    T_today = today_inputs['avg_temperature_f']
    if is_next_day_weekend:
        base_load = L_today * 0.90  
    else:
        base_load = L_today * 1.05 
    temp_diff = 65 - T_today
    if temp_diff > 0:
        temp_adj = base_load * 0.008 * temp_diff  
    else:
        temp_adj = -base_load * 0.01 * abs(temp_diff)  

    estimated_load = base_load + temp_adj
    if not is_next_day_weekend and estimated_load < L_today * 0.95:
        estimated_load = L_today * 0.95

    print(f"[Load Estimator] Base load: {base_load:.1f}, Temp adj: {temp_adj:.1f}, "
          f"Estimated load: {estimated_load:.1f}")
    return estimated_load

import datetime

def is_next_day_weekend(hour_ept):
    """
    Returns True if the day **after** the given date-time string `hour_ept` is a weekend (Saturday or Sunday).
    
    Parameters:
    - hour_ept: str in 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS' format
    
    Returns:
    - bool: True if next day is Saturday (5) or Sunday (6), else False
    """
    date_part = hour_ept.split(' ')[0]  # strip time if provided
    dt = datetime.datetime.strptime(date_part, "%Y-%m-%d")
    next_day = dt + datetime.timedelta(days=1)
    return next_day.weekday() >= 5


def predict_next_day_coe(today_inputs, is_next_day_weekend=False, is_next_day_holiday=False):
    """
    Predicts next day COE using today's data.
    Internally estimates next day load (no input needed).
    """
    P0_raw = today_inputs.get('avg_coe_mw', 25.0)
    P0 = max(P0_raw, 25.0)

    L_today = today_inputs['forecast_load_mw']
    G = today_inputs['total_mw']
    O = today_inputs['total_outages_mw']
    T = today_inputs['avg_temperature_f']
    W = today_inputs['avg_wind_speed']
    C = today_inputs['avg_cloud_cover']
    Pcp = today_inputs['avg_chance_precip']
    Rs = today_inputs.get('solar_forecast', 0.0)
    Rw = today_inputs.get('wind_forecast', 0.0)
    hour_ept = today_inputs['hour_ept']

    today_is_weekend = is_weekend(hour_ept)
    print(today_is_weekend)
    print(is_next_day_weekend)
    next_day_load_est = estimate_next_day_load(today_inputs, is_next_day_weekend)
    available = max(G - O, 0.0)
    shortage_ratio = max(L_today - available, 0.0) / L_today
    if is_next_day_weekend or is_next_day_holiday:
        shortage_ratio = min(shortage_ratio, 0.6)

    scarcity_prem = P0 * 0.18 * shortage_ratio
    temp_pct = 0.006 * (65.0 - T)
    if W < 5:
        wind_pct = 0.01
    elif W <= 10:
        wind_pct = 0.005
    else:
        wind_pct = -0.005
    cloud_pct = 0.005 if C > 60 else 0.0
    precip_pct = 0.005 if Pcp > 50 else 0.0
    weather_prem = P0 * (temp_pct + wind_pct + cloud_pct + precip_pct)

    outage_prem = P0 * 0.003 * (O / 1000.0)
    ren_ratio = (Rs + Rw) / L_today
    ren_disc = P0 * min(ren_ratio, 0.15)
    load_delta_pct = (next_day_load_est - L_today) / L_today
    load_delta_pct = max(min(load_delta_pct, 0.3), -0.3)
    calendar_adj = calendar_transition_adjustment(today_is_weekend, is_next_day_weekend, load_delta_pct)
    holiday_adj = -0.05 if is_next_day_holiday and not is_next_day_weekend else 0.0

    total_calendar_factor = 1.0 + calendar_adj + holiday_adj
    raw_coe = P0 + scarcity_prem + weather_prem + outage_prem - ren_disc
    adjusted_coe = raw_coe * total_calendar_factor
    coe = max(min(adjusted_coe, 1.5 * P0), 0.5 * P0)

    return round(coe, 2)



def predict_next_day_load(today_inputs, is_next_day_weekend):
    """
    Predicts next day load based on today's data, calendar transition logic, weather, and outages.

    Parameters:
    - today_inputs: dict of today's load, weather, outages, etc.
    - is_next_day_weekend: bool

    Returns:
    - float: estimated next day forecast load (MW)
    """

    L_today = today_inputs['forecast_load_mw']
    T_today = today_inputs['avg_temperature_f']
    O = today_inputs['total_outages_mw']
    forecast_load = L_today

    today_is_weekend = is_weekend(today_inputs['hour_ept'])
    
    temp_diff = T_today - 65
    outage_ratio = O / L_today if L_today > 0 else 0
    adj_multiplier = load_transition_adjustment(today_is_weekend, is_next_day_weekend, temp_diff, outage_ratio)
    next_day_load = forecast_load * adj_multiplier

    print(f"Estimated next day load: {next_day_load:.2f} MW based on multiplier {adj_multiplier:.3f}")

    return next_day_load


def predict_coe(inputs):

    next_day_is_weekend =is_next_day_weekend(inputs['hour_ept']) 
    predicted_coe = predict_next_day_coe(inputs, is_next_day_weekend=next_day_is_weekend)
    print("Predicted COE is", predicted_coe)
    ans=f"Predicted coe for next day: {predicted_coe:.2f} MW"
    return ans


def predict_load(inputs):
    next_day_is_weekend =is_next_day_weekend(inputs['hour_ept']) 
    estimated_load = predict_next_day_load(inputs, next_day_is_weekend)
    print(f"Estimated Load for next day: {estimated_load:.2f} MW")
    ans=f"Estimated Load for next day: {estimated_load:.2f} MW"
    return ans