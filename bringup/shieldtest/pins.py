"""Pi pin map of the shield as built (production netlist, Nereus_Pi_Shield_Adin2111/production/netlist.ipc).

BCM GPIO numbers. DESIGN.md's pin map predates the final EE drop; this file follows the netlist.
"""

ADIN_PWR = 23        # J1.16, R43 100k pull-down, switches U2/U3
ADIN_RST_N = 24      # J1.18, active low, no external pull
ADIN_INT_N = 25      # J1.22, R1 1.5k to ADIN_VDDIO
ADIN_TIMER = 16      # J1.36, R47 150 ohm into SPI_CFG1 strap: input only
SPI0_PINS = (8, 9, 10, 11)  # CE0, MISO, MOSI, SCLK
I2C0_SDA, I2C0_SCL = 0, 1   # J1.27 / J1.28: INA232 0x41, ADS1115 0x48
I2C3_SDA, I2C3_SCL = 22, 27  # J1.15 / J1.13: Qwiic J3, software i2c-gpio bus 3
MOTOR_IN1 = 13       # J1.33, PWM1 (alt0)
MOTOR_IN2 = 18       # J1.12, PWM0 (alt5)
MOTOR_NSLEEP = 5     # J1.29, MP6550 nSLEEP_HB
ADC_ALERT_N = 4      # J1.7, R49 10k to shield 3V3
PAYLOAD_EN = 26      # J1.37, R42 10k pull-down
PAYLOAD_FAULT_N = 6  # J1.31, R35 100k to PI_3V3

PWM_CHANNEL_IN2 = 0  # pwmchip0/pwm0 = GPIO18
PWM_CHANNEL_IN1 = 1  # pwmchip0/pwm1 = GPIO13

I2C0_BUS = 0
I2C3_BUS = 3
SPI_BUS, SPI_CS = 0, 0
