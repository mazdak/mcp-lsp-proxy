package main

import "fmt"

// Person represents a person with a name and age
type Person struct {
	Name string
	Age  int
}

// Greet returns a greeting message for a person
func Greet(p Person) string {
	return fmt.Sprintf("Hello, %s! You are %d years old.", p.Name, p.Age)
}

// Calculator provides basic arithmetic operations
type Calculator struct{}

// Add returns the sum of two integers
func (c Calculator) Add(a, b int) int {
	return a + b
}

// Multiply returns the product of two integers
func (c Calculator) Multiply(a, b int) int {
	return a * b
}

func main() {
	person := Person{Name: "Alice", Age: 30}
	greeting := Greet(person)
	fmt.Println(greeting)
	
	calc := Calculator{}
	sum := calc.Add(10, 20)
	fmt.Printf("10 + 20 = %d\n", sum)
	
	product := calc.Multiply(5, 6)
	fmt.Printf("5 * 6 = %d\n", product)
}