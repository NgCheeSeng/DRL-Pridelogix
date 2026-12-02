from datetime import date, timedelta

from pridelogix.domain import Booking, Warehouse


def demo_week(start: date):
    for offset in range(5):
        day = start + timedelta(days=offset)
        sample = [
            ("Merdeka Homeware", "inbound", "container", "08:30", "09:30", 105, None),
            ("Straits Retail", "outbound", "truck", "09:30", "10:30", 60, 45),
            ("Tanjung Supply", "inbound", "container", "11:15", "12:45", 120, None),
            ("Bayside Stores", "outbound", "truck", "13:00", "14:00", 60, 30),
            ("Meridian Goods", "outbound", "truck", "14:30", "15:30", 75, 30),
        ]
        bookings = [Booking(id=f"DEMO-{day:%y%m%d}-{index + 1:02d}", day=day, customer=customer,
                            direction=direction, vehicle=vehicle, eta=eta, arrival_until=due,
                            service_minutes=duration, prep_minutes=prep)
                    for index, (customer, direction, vehicle, eta, due, duration, prep) in enumerate(sample)
                    if offset == 0 or index != (offset + 1) % len(sample)]
        site = Warehouse(arrivals={bookings[1].id: "11:00"}) if offset == 2 else Warehouse()
        yield day, bookings, site
